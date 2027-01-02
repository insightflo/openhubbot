"""Issues #540 & #541: task_review:<id> Decision Detail/Actions & #simplePendingPill SSOT Parity.

Verifies end-to-end against a real Bun broker + real headless Chrome:
1. Issue #540:
   - `GET /api/executive-overview/decisions/task_review:<id>` returns 200 with full
     `what_and_why` (including `linked_task.updates` & `linked_ledger`),
     `facts_and_impact`, `source_anchor`, `fence` (`revision_token` matching list),
     and `action_history`.
   - Already-`done` / `in_progress` tasks return 200 read-only (`can_decide: false`),
     NOT 404; nonexistent task IDs return 404; invalid IDs return 400.
   - `POST /api/executive-overview/decisions/task_review:<id>/act` supports
     confirmation-gated, CAS-fenced, idempotent `approve_task_review` (`complete_task`),
     `reopen_task` (`return_to_in_progress`), and `request_clarification`.
2. Issue #541:
   - `GET /api/inbox` exposes `canonical_ceo_total` matching `GET /api/executive-overview`
     and `GET /api/executive-overview/decisions` even when `counts.unblock` has many
     overdue tasks/schedules.
   - `#simplePendingPill` displays `canonical_ceo_total` (e.g. 1, NOT 7), jumps to
     `#ovCardDecisions` with the exact same item, opens `task_review:<id>` detail
     cleanly (200), and hides immediately once `canonical_ceo_total === 0`.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _find_chrome() -> str | None:
    for candidate in (
        os.environ.get("CHROME_BIN"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ):
        if candidate and os.path.exists(candidate):
            return candidate
    return None


class _LiveBroker:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
        self.port = _free_port()
        self.hub_token = secrets.token_hex(24)
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.pop("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC", None)
        env.update(
            {
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": self.hub_token,
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "PEERS_SCHEDULE_WAKEUP_INTERVAL_MS": "0",
                "PEERS_SCHEDULE_WAKEUP_MAX_COUNT": "3",
            }
        )
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                err = self.proc.stderr.read() if self.proc.stderr else ""
                raise RuntimeError(f"broker exited early: {err}")
            try:
                st, _ = self.req("GET", "/health", auth=None)
                if st == 200:
                    return
            except Exception:
                time.sleep(0.05)
        self.close()
        raise RuntimeError("broker startup timeout")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.proc.stderr:
            self.proc.stderr.close()
        self.tmp.cleanup()

    def req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        auth: str | None = "HUB",
    ) -> tuple[int, dict]:
        headers: dict[str, str] = {}
        if auth == "HUB":
            headers["Authorization"] = f"Bearer {self.hub_token}"
        elif auth:
            headers["Authorization"] = f"Bearer {auth}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw.decode("utf-8")) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                parsed = {"raw": raw.decode("utf-8", errors="replace")}
            return exc.code, parsed


class Issue540And541Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.broker = _LiveBroker()
        _, human = self.broker.req("POST", "/api/peers", {"alias": "CEO", "role": "human", "kind": "peer"})
        _, worker = self.broker.req("POST", "/api/peers", {"alias": "워커봇", "role": "bot", "kind": "peer"})
        _, tok = self.broker.req("POST", f"/api/peers/{worker['id']}/tokens", {"label": "worker-tok"})
        self.human_id = str(human["id"])
        self.worker_id = str(worker["id"])
        self.worker_token = str(tok["token"])

    def tearDown(self) -> None:
        self.broker.close()

    def _create_task(self, title: str, *, status: str = "review", description: str = "", due_at: str | None = None) -> dict:
        body: dict = {
            "title": title,
            "description": description,
            "status": status,
            "assignees": [self.worker_id],
            "open_room": True,
        }
        if due_at:
            body["due_at"] = due_at
        st, resp = self.broker.req("POST", "/api/tasks", body)
        self.assertEqual(st, 201, resp)
        return resp["task"]

    def test_01_task_review_detail_and_readonly_history(self) -> None:
        # Invalid & nonexistent IDs
        for bad_id, expected_err in [
            ("task_review:abc", "invalid_task_id"),
            ("task_review:0", "invalid_task_id"),
            ("task_review:-3", "invalid_task_id"),
            ("task_review:", "invalid_decision_id"),
        ]:
            st, payload = self.broker.req("GET", f"/api/executive-overview/decisions/{bad_id}")
            self.assertEqual(st, 400, (bad_id, payload))
            self.assertEqual(payload.get("error"), expected_err)

        st_nf, nf = self.broker.req("GET", "/api/executive-overview/decisions/task_review:999999")
        self.assertEqual(st_nf, 404, nf)
        self.assertEqual(nf.get("error"), "decision_not_found")

        # Create a review task with updates, room messages, and linked ledger
        tk = self._create_task(
            "Q2 파트너십 제안서 최종 검토",
            status="review",
            description="파트너사별 단가표와 일정표를 포함해 초안을 완성했습니다.",
        )
        tid = int(tk["id"])
        room_id = tk["room_id"] or f"task:{tid}"
        st_patch, _ = self.broker.req(
            "PATCH",
            f"/api/tasks/{tid}",
            {"add_update": "초안 작성 및 내부 검수 완료, 대표님 최종 승인 요청드립니다.", "by": self.worker_id},
        )
        self.assertEqual(st_patch, 200)
        st_msg, msg = self.broker.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.worker_id,
                "to_id": self.human_id,
                "room_id": room_id,
                "text": "제안서 PDF 첨부 완료했습니다. 확인 부탁드립니다.",
                "auto_task": False,
            },
        )
        self.assertEqual(st_msg, 201, msg)

        # Link a shared_states ledger entry
        conn = sqlite3.connect(self.broker.db_path)
        now_iso = _iso(datetime.now(timezone.utc))
        conn.execute(
            """INSERT INTO shared_states (bot_id, topic_key, topic, status, summary, next_action, task_id, created_at, updated_at)
               VALUES (?, 'q2-partner', 'Q2 파트너십', 'in_progress', '제안서 초안 완료', '대표님 최종 승인', ?, ?, ?)""",
            (self.worker_id, tid, now_iso, now_iso),
        )
        conn.commit()
        conn.close()

        # Bot peer token must be rejected with 403
        st_forb, _ = self.broker.req("GET", f"/api/executive-overview/decisions/task_review:{tid}", auth=self.worker_token)
        self.assertEqual(st_forb, 403)

        # Compare revision_token between list and detail
        st_list, lst = self.broker.req("GET", "/api/executive-overview/decisions?status=open&lane=ceo&dedup=1")
        self.assertEqual(st_list, 200, lst)
        listed = next((x for x in lst["items"] if x["id"] == f"task_review:{tid}"), None)
        self.assertIsNotNone(listed, lst)

        st_det, det = self.broker.req("GET", f"/api/executive-overview/decisions/task_review:{tid}")
        self.assertEqual(st_det, 200, det)
        self.assertTrue(det["ok"])
        self.assertEqual(det["id"], f"task_review:{tid}")
        self.assertEqual(det["source_kind"], "task_review")
        self.assertEqual(det["source_id"], tid)
        self.assertEqual(det["fence"]["state"], "review")
        self.assertTrue(det["fence"]["can_decide"])
        self.assertFalse(det["fence"]["can_defer"])
        self.assertTrue(det["fence"]["can_request_clarification"])
        self.assertIsNone(det["fence"]["read_only_reason"])
        self.assertEqual(det["fence"]["revision_token"], listed["revision_token"])

        what = det["what_and_why"]
        self.assertEqual(what["title"], "Q2 파트너십 제안서 최종 검토")
        self.assertIn("제안서 PDF", what["situation"])
        self.assertEqual(what["linked_task"]["id"], tid)
        self.assertTrue(any("최종 승인 요청" in u["text"] for u in what["linked_task"]["updates"]))
        self.assertIsNotNone(what["linked_ledger"])
        self.assertEqual(what["linked_ledger"]["topic"], "Q2 파트너십")

        anchor = det["source_anchor"]
        self.assertIn(anchor["status"], ("exact_room", "exact_message"))
        self.assertEqual(anchor["room_id"], room_id)
        self.assertTrue(any("제안서 PDF" in m["text"] for m in anchor["context_messages"]))
        self.assertEqual(anchor["target_bot_id"], self.worker_id)
        self.assertIn("action_history", det)

        # Already-done task must return 200 read-only (NOT 404!)
        done_tk = self._create_task("이미 완료된 업무", status="done", description="완료됨")
        st_done, done_det = self.broker.req("GET", f"/api/executive-overview/decisions/task_review:{done_tk['id']}")
        self.assertEqual(st_done, 200, done_det)
        self.assertEqual(done_det["fence"]["state"], "done")
        self.assertFalse(done_det["fence"]["can_decide"])
        self.assertTrue(done_det["fence"]["read_only_reason"])

    def test_02_task_review_approve_idempotency_and_cas(self) -> None:
        tk = self._create_task("승인 테스트 업무", status="review", description="검토 요청")
        tid = int(tk["id"])
        st_d, det = self.broker.req("GET", f"/api/executive-overview/decisions/task_review:{tid}")
        self.assertEqual(st_d, 200, det)
        rev = det["fence"]["revision_token"]

        # confirm: true is required
        st_nc, nc = self.broker.req(
            "POST",
            f"/api/executive-overview/decisions/task_review:{tid}/act",
            {"action": "approve_task_review", "expected_state": "review", "expected_revision_token": rev},
        )
        self.assertEqual(st_nc, 400, nc)
        self.assertEqual(nc.get("error"), "confirmation_required")

        # Stale revision_token returns 409 without mutating task
        st_stale, stale = self.broker.req(
            "POST",
            f"/api/executive-overview/decisions/task_review:{tid}/act",
            {
                "action": "approve_task_review",
                "confirm": True,
                "expected_state": "review",
                "expected_revision_token": "0000000000000000",
                "idempotency_key": "stale-1",
            },
        )
        self.assertEqual(st_stale, 409, stale)
        self.assertEqual(stale.get("error"), "decision_state_conflict")

        # Approve completion (review -> done)
        st_ok, res = self.broker.req(
            "POST",
            f"/api/executive-overview/decisions/task_review:{tid}/act",
            {
                "action": "approve_task_review",
                "confirm": True,
                "note": "검토 완료, 승인합니다.",
                "expected_state": "review",
                "expected_revision_token": rev,
                "idempotency_key": "approve-idem-1",
            },
        )
        self.assertEqual(st_ok, 200, res)
        self.assertTrue(res["ok"])
        self.assertFalse(res["duplicate"])
        self.assertEqual(res["state"], "done")
        self.assertTrue(res["completed_at"])
        self.assertNotEqual(res["revision_token"], rev)

        # Verify DB columns updated atomically
        conn = sqlite3.connect(self.broker.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT status, completed_at, revision, status_changed_at, status_changed_by, updates_json, latest_update FROM tasks WHERE id = ?",
            (tid,),
        ).fetchone()
        conn.close()
        self.assertEqual(row["status"], "done")
        self.assertTrue(row["completed_at"])
        self.assertGreaterEqual(int(row["revision"]), 2)
        self.assertTrue(row["status_changed_at"])
        self.assertEqual(row["status_changed_by"], "human")
        self.assertIn("검토 완료, 승인합니다.", row["latest_update"])
        self.assertIn("검토 완료, 승인합니다.", row["updates_json"])

        # Idempotent replay returns 200 duplicate=True
        st_dup, dup = self.broker.req(
            "POST",
            f"/api/executive-overview/decisions/task_review:{tid}/act",
            {
                "action": "approve_task_review",
                "confirm": True,
                "expected_state": "review",
                "expected_revision_token": rev,
                "idempotency_key": "approve-idem-1",
            },
        )
        self.assertEqual(st_dup, 200, dup)
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["state"], "done")

        # Subsequent act with new key returns 409
        st_again, again = self.broker.req(
            "POST",
            f"/api/executive-overview/decisions/task_review:{tid}/act",
            {
                "action": "approve_task_review",
                "confirm": True,
                "idempotency_key": "approve-idem-2",
            },
        )
        self.assertEqual(st_again, 409, again)
        self.assertEqual(again.get("error"), "decision_already_closed")

        # GET after approval returns 200 read-only with action_history
        st_after, after = self.broker.req("GET", f"/api/executive-overview/decisions/task_review:{tid}")
        self.assertEqual(st_after, 200, after)
        self.assertFalse(after["fence"]["can_decide"])
        self.assertEqual(after["fence"]["state"], "done")
        self.assertTrue(any(h["action"] == "approve_task_review" for h in after["action_history"]))

    def test_03_task_review_clarification_and_reopen(self) -> None:
        tk = self._create_task("반려 및 설명요청 테스트 업무", status="review", description="초안 보고")
        tid = int(tk["id"])
        room_id = tk["room_id"] or f"task:{tid}"
        _, det = self.broker.req("GET", f"/api/executive-overview/decisions/task_review:{tid}")
        rev = det["fence"]["revision_token"]

        # 1) request_clarification posts into task:<id> room for assignee without closing review
        st_cl, cl = self.broker.req(
            "POST",
            f"/api/executive-overview/decisions/task_review:{tid}/act",
            {
                "action": "request_clarification",
                "confirm": True,
                "note": "비용 산출 근거를 덧붙여 주세요.",
                "idempotency_key": "clar-1",
            },
        )
        self.assertEqual(st_cl, 200, cl)
        self.assertEqual(cl["target_bot_id"], self.worker_id)
        self.assertEqual(cl["room_id"], room_id)

        # Verify clarification message exists in task room
        conn = sqlite3.connect(self.broker.db_path)
        cl_msg = conn.execute(
            "SELECT room_id, to_id, text FROM messages WHERE id = ?",
            (cl["message_id"],),
        ).fetchone()
        conn.close()
        self.assertIsNotNone(cl_msg)
        self.assertEqual(cl_msg[0], room_id)
        self.assertEqual(cl_msg[1], self.worker_id)
        self.assertIn("비용 산출 근거", cl_msg[2])

        # 2) return_to_in_progress / reopen_task transitions review -> in_progress
        st_re, re_res = self.broker.req(
            "POST",
            f"/api/executive-overview/decisions/task_review:{tid}/act",
            {
                "action": "return_to_in_progress",
                "confirm": True,
                "note": "지표 검증 후 다시 제출해 주세요.",
                "expected_state": "review",
                "expected_revision": rev,
                "idempotency_key": "reopen-1",
            },
        )
        self.assertEqual(st_re, 200, re_res)
        self.assertEqual(re_res["state"], "in_progress")
        self.assertIsNone(re_res["completed_at"])

        # Re-read detail: 200 read-only in_progress
        st_after, after = self.broker.req("GET", f"/api/executive-overview/decisions/task_review:{tid}")
        self.assertEqual(st_after, 200, after)
        self.assertEqual(after["fence"]["state"], "in_progress")
        self.assertFalse(after["fence"]["can_decide"])

    def test_04_inbox_canonical_ceo_total_parity_and_chrome_e2e(self) -> None:
        # Seed 1 review task + 5 overdue in_progress tasks + 2 wakeup-limited schedules
        # so legacy /api/inbox counts.unblock is 8 (1 review + 5 overdue + 2 schedules),
        # while canonical_ceo_total is strictly 1 (the 1 task_review)!
        past_iso = _iso(datetime.now(timezone.utc) - timedelta(hours=6))
        rev_tk = self._create_task(
            "단일 완료 검토 안건",
            status="review",
            description="대표님 승인 대기 중인 유일한 결정 안건입니다.",
        )
        rev_tid = int(rev_tk["id"])
        rev_room = rev_tk["room_id"] or f"task:{rev_tid}"
        self.broker.req(
            "PATCH",
            f"/api/tasks/{rev_tid}",
            {"add_update": "최종 검수 완료, 완료 승인 부탁드립니다.", "by": self.worker_id},
        )
        self.broker.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.worker_id,
                "to_id": self.human_id,
                "room_id": rev_room,
                "text": "검토 준비 완료했습니다.",
                "auto_task": False,
            },
        )

        for idx in range(5):
            self._create_task(f"지연 진행 업무 #{idx + 1}", status="in_progress", due_at=past_iso)

        conn = sqlite3.connect(self.broker.db_path)
        now_iso = _iso(datetime.now(timezone.utc))
        for idx in range(2):
            conn.execute(
                """INSERT INTO bot_schedules (
                     bot_id, theme, title, why, details, scheduled_at, duration_min, status,
                     room_id, created_by, updated_by, created_at, updated_at, wakeup_count
                   ) VALUES (?, 'ops', ?, '', '', ?, 30, 'pending', 'grp:sched', 'hubbot', 'hubbot', ?, ?, 3)""",
                (self.worker_id, f"깨우기 제한 일정 #{idx + 1}", past_iso, now_iso, now_iso),
            )
        conn.commit()
        conn.close()

        # Verify backend parity across /api/inbox, /api/executive-overview, /api/executive-overview/decisions, /api/snapshot
        st_inb, inb = self.broker.req("GET", "/api/inbox")
        self.assertEqual(st_inb, 200, inb)
        self.assertEqual(inb["counts"]["decide"], 0)
        self.assertGreaterEqual(inb["counts"]["unblock"], 7)
        self.assertEqual(inb["canonical_ceo_total"], 1)
        self.assertEqual(inb["counts"]["canonical_ceo_total"], 1)

        st_ov, ov = self.broker.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st_ov, 200, ov)
        self.assertEqual(ov["kpis"]["ceo_decisions"]["total"], 1)
        self.assertEqual(len(ov["decisions"]), 1)
        self.assertEqual(ov["decisions"][0]["id"], f"task_review:{rev_tid}")

        st_dec, dec_list = self.broker.req("GET", "/api/executive-overview/decisions?lane=ceo&status=open&dedup=1")
        self.assertEqual(st_dec, 200, dec_list)
        self.assertEqual(dec_list["canonical_ceo_total"], 1)
        self.assertEqual([x["id"] for x in dec_list["items"]], [f"task_review:{rev_tid}"])

        st_snap, snap = self.broker.req("GET", "/api/snapshot")
        self.assertEqual(st_snap, 200, snap)
        self.assertEqual(snap["ceo_decisions_count"], 1)

        # Real headless Chrome E2E: pill shows 1 (NOT 7/8), click pill -> click task_review -> 200 detail -> approve -> pill hides!
        chrome = _find_chrome()
        if not chrome:
            self.skipTest("Chrome/Chromium not installed")

        cdp_port = _free_port()
        profile_dir = tempfile.mkdtemp(prefix="chrome-540-")
        cproc = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={profile_dir}",
                "--window-size=1440,900",
                "--lang=ko-KR",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            ws_url = None
            deadline = time.time() + 12.0
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=1) as resp:
                        pages = json.loads(resp.read().decode("utf-8"))
                    for p in pages:
                        if p.get("type") == "page" and p.get("webSocketDebuggerUrl"):
                            ws_url = p["webSocketDebuggerUrl"]
                            break
                    if ws_url:
                        break
                except Exception:
                    time.sleep(0.1)
            self.assertIsNotNone(ws_url, "Chrome CDP page not ready")

            script = f"""
const ws = new WebSocket({json.dumps(ws_url)});
const base = {json.dumps(self.broker.base)};
const token = {json.dumps(self.broker.hub_token)};
const revDecId = {json.dumps(f"task_review:{rev_tid}")};

function send(method, params = {{}}) {{
  return new Promise((resolve, reject) => {{
    const id = Math.floor(Math.random() * 1e9);
    const onMsg = (ev) => {{
      const msg = JSON.parse(ev.data);
      if (msg.id === id) {{
        ws.removeEventListener('message', onMsg);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      }}
    }};
    ws.addEventListener('message', onMsg);
    ws.send(JSON.stringify({{ id, method, params }}));
  }});
}}

ws.addEventListener('open', async () => {{
  try {{
    await send('Page.enable');
    await send('Runtime.enable');
    await send('Page.addScriptToEvaluateOnNewDocument', {{ source: "try{{localStorage.setItem('peers_bridge.lang','ko');}}catch{{}}" }});
    await send('Page.navigate', {{ url: base + '/dashboard' }});
    for (let i = 0; i < 80; i++) {{
      const ready = await send('Runtime.evaluate', {{ expression: "typeof window.openExecDecisionDetail === 'function'", returnByValue: true }}).catch(() => null);
      if (ready && ready.result && ready.result.value === true) break;
      await new Promise(r => setTimeout(r, 100));
    }}
    const expr = `(async () => {{
      async function waitFor(fn, ms = 10000) {{
        const end = Date.now() + ms;
        while (Date.now() < end) {{
          const v = fn();
          if (v) return v;
          await new Promise(r => setTimeout(r, 60));
        }}
        throw new Error('waitFor timeout');
      }}
      await waitFor(() => document.readyState === 'complete' && typeof window.openExecDecisionDetail === 'function');
      const res = await fetch('/api/auth/session', {{
        method: 'POST',
        headers: {{ Authorization: 'Bearer ' + ${{JSON.stringify(token)}}, 'Content-Type': 'application/json' }},
        body: '{{}}',
        credentials: 'include',
      }});
      if (!res.ok) throw new Error('session failed ' + res.status);
      if (typeof refresh === 'function') await refresh();
      if (typeof refreshCeoInbox === 'function') await refreshCeoInbox({{ silent: true }});
      if (typeof refreshExecutiveOverviewV4 === 'function') await refreshExecutiveOverviewV4();

      const pill = document.getElementById('simplePendingPill');
      const pillLbl = document.getElementById('simplePendingPillLabel');
      await waitFor(() => pill && !pill.hidden && pill.dataset.count === '1');
      await waitFor(() => document.querySelector('#ovCardDecisions .ov-item-act'));

      const out = {{
        pillHiddenBefore: pill.hidden,
        pillCountBefore: pill.dataset.count,
        pillLabelBefore: pillLbl ? pillLbl.textContent : '',
        ovCardBadge: document.querySelector('#ovCardDecisions .exec-head-controls .exec-tag')?.textContent || '',
        ovItemCount: document.querySelectorAll('#ovCardDecisions .ov-item').length,
      }};

      // Bilingual locale verification (ko -> en -> ko) via real #langToggle
      document.getElementById('langToggle')?.click();
      await waitFor(() => (pillLbl?.textContent || '').includes('decisions needed'));
      out.pillLabelEn = pillLbl ? pillLbl.textContent : '';
      document.getElementById('langToggle')?.click();
      await waitFor(() => (pillLbl?.textContent || '') === '결정 필요 1건');
      out.pillLabelKoRestored = pillLbl ? pillLbl.textContent : '';

      // Click #simplePendingPill -> jumps to #ovCardDecisions -> click task_review item
      pill.click();
      await new Promise(r => setTimeout(r, 80));
      document.querySelector('#ovCardDecisions .ov-item-act').click();

      // Wait for full-width task_review detail workspace to load (200 OK, zero error)
      await waitFor(() => document.querySelector('[data-dec-approve-task-btn="1"]'));
      out.detailError = window.execDecisionState.detailError;
      out.detailId = window.execDecisionState.detailData?.id || '';
      out.sections = Array.from(document.querySelectorAll('[data-dec-section]')).map(el => el.dataset.decSection);
      out.hasTaskUpdates = Boolean(document.querySelector('[data-dec-task-updates="1"]'));
      out.hasApproveBtn = Boolean(document.querySelector('[data-dec-approve-task-btn="1"]'));
      out.hasReopenBtn = Boolean(document.querySelector('[data-dec-reopen-task-btn="1"]'));
      out.hasClarifyBtn = Boolean(document.querySelector('[data-dec-clarify-btn="1"]'));
      out.anchorText = document.querySelector('[data-dec-section="source_anchor"]')?.textContent || '';

      // Click Approve -> confirm inline -> verify done & #simplePendingPill hides!
      document.querySelector('[data-dec-approve-task-btn="1"]').click();
      await waitFor(() => document.querySelector('[data-dec-confirm-submit="1"]'));
      document.querySelector('[data-dec-confirm-submit="1"]').click();
      await waitFor(() => window.execDecisionState.detailData?.fence?.state === 'done');
      if (typeof refreshCeoInbox === 'function') await refreshCeoInbox({{ silent: true }});
      await waitFor(() => pill.hidden && pill.dataset.count === '0');

      out.finalState = window.execDecisionState.detailData.fence.state;
      out.finalCanDecide = window.execDecisionState.detailData.fence.can_decide;
      out.pillHiddenAfter = pill.hidden;
      out.pillCountAfter = pill.dataset.count;
      return out;
    }})()`;
    const evRes = await send('Runtime.evaluate', {{ expression: expr, awaitPromise: true, returnByValue: true }});
    if (evRes.exceptionDetails) {{
      console.error('EVAL_ERR', JSON.stringify(evRes.exceptionDetails));
      process.exit(1);
    }}
    console.log(JSON.stringify(evRes.result.value));
    process.exit(0);
  }} catch (e) {{
    console.error('CDP_ERR', e);
    process.exit(1);
  }}
}});
"""
            with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
                fh.write(script)
                fh.flush()
                proc = subprocess.run(["bun", fh.name], capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(proc.returncode, 0, f"Chrome E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            out = json.loads(proc.stdout)
            self.assertFalse(out["pillHiddenBefore"])
            self.assertEqual(out["pillCountBefore"], "1")
            self.assertEqual(out["pillLabelBefore"], "결정 필요 1건")
            self.assertEqual(out["pillLabelEn"], "1 decisions needed")
            self.assertEqual(out["pillLabelKoRestored"], "결정 필요 1건")
            self.assertEqual(out["ovCardBadge"], "1건")
            self.assertEqual(out["ovItemCount"], 1)
            self.assertEqual(out["detailError"], "")
            self.assertEqual(out["detailId"], f"task_review:{rev_tid}")
            self.assertEqual(
                out["sections"],
                ["what_and_why", "facts_and_impact", "options_and_actions", "source_anchor"],
            )
            self.assertTrue(out["hasTaskUpdates"])
            self.assertTrue(out["hasApproveBtn"])
            self.assertTrue(out["hasReopenBtn"])
            self.assertTrue(out["hasClarifyBtn"])
            self.assertIn("검토 준비 완료했습니다.", out["anchorText"])
            self.assertEqual(out["finalState"], "done")
            self.assertFalse(out["finalCanDecide"])
            self.assertTrue(out["pillHiddenAfter"])
            self.assertEqual(out["pillCountAfter"], "0")

            # Verify /api/inbox now reports canonical_ceo_total == 0 even while overdue unblock items remain
            _, inb_after = self.broker.req("GET", "/api/inbox")
            self.assertEqual(inb_after["canonical_ceo_total"], 0)
            self.assertEqual(inb_after["counts"]["canonical_ceo_total"], 0)
            self.assertGreaterEqual(inb_after["counts"]["unblock"], 7)
        finally:
            cproc.terminate()
            try:
                cproc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cproc.kill()
            shutil.rmtree(profile_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
