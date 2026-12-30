"""Stage A Backend Tests for Issue #478 — Executive Company Dashboard v4.

Verifies:
1. True state-transition activity spans (`broker/peer_activity_spans.ts`):
   - Same-state heartbeat deduplication (no row explosion / write amplification)
   - Exact state transitions (`idle` -> `working` -> `waiting` -> `idle` -> `offline`)
   - Restart / crash gap recorded as closed `unknown` (`source='system'`) span
   - Retention rollup (>35d closed spans folded into `peer_state_daily` KST buckets)
   - Exact `24h`/`7d`/`30d` clipping, `registered_at` respect, `utilization_pct=None`
     when unmeasured (NEVER 0%), and zero estimation from message counts or `last_seen`.
2. Separated Human Unread / Bot Delivery / Legacy Orphan Queues (`broker/message_queues.ts`):
   - 443 human unread + N bot delivery + legacy `'dashboard'` & unknown orphan backlog
   - Exact counts, preserved original `room_id` & `message_id`, pagination, zero cross-leakage
   - `POST /api/queues/human-unread/ack`: requires `confirm: true`, enforces human `to_id`
     scope (cannot mutate bot `delivered=0` rows or `human_approvals`), handles >100 IDs
     in one transaction without 400, preserves message rows, writes `queue_ack` audit event,
     idempotent on duplicate re-ack
   - Hardened `POST /api/messages/read` (>100 IDs, peer-token & human-cookie scoping)
   - `POST /api/queues/bot-delivery/:botId/retry`: policy-checked, never force-marks
     `delivered=1`, rejects human peers & unconfirmed calls.
3. Dual-link Org × Business Matrix & Unified Executive Overview SSOT (`broker/executive_overview.ts`):
   - Empty DB returns honest `unmeasured` / `unlinked` with zero crashes
   - `company_units.unit_kind` & `tasks.org_unit_id` / `tasks.business_unit_id` validation
   - All 4 dual-link matrix cases (both linked, only business w/ unassigned or multi-org bot,
     only org, neither) + unique single-org bot membership
   - Native business measure `window` preserved across `24h`/`7d`/`30d` toggles
   - Live `operations.snapshot` vs rolling `operations.last_24h` separation
   - Bot per-peer tokens rejected with HTTP 403 across all new endpoints.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class BrokerHarness:
    """Minimal isolated broker runner backed by a temporary SQLite DB."""

    def __init__(self, db_path: Path | None = None, extra_env: dict[str, str] | None = None) -> None:
        self._tmp = tempfile.TemporaryDirectory() if db_path is None else None
        self.db_path = db_path or (Path(self._tmp.name) / "peers.db")
        self.port = _free_port()
        self.hub_token = secrets.token_hex(24)
        self.base = f"http://127.0.0.1:{self.port}"
        self.cookie = ""
        self._extra_env = dict(extra_env or {})
        self.proc: subprocess.Popen[str] | None = None

    def start(self) -> None:
        env = os.environ.copy()
        env.pop("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC", None)
        env.update({
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_PORT": str(self.port),
            "CLAUDE_PEERS_DB": str(self.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": self.hub_token,
            "PEERS_HUBBOT_PROBE_MS": "0",
            "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
            "HUBBOT_ROUTINE_INTERVAL_MS": "0",
            "PEERS_ORG_REVIEW_TICK_MS": "0",
            "PEERS_COMPANY_TICK_MS": "0",
            "PEERS_PERSON_QUESTIONS_TICK_MS": "0",
            **self._extra_env,
        })
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                stderr = self.proc.stderr.read() if self.proc.stderr else ""
                raise RuntimeError(f"broker exited early ({self.proc.returncode}): {stderr}")
            try:
                status, _ = self.req("GET", "/health", token=None)
                if status == 200:
                    return
            except Exception:
                time.sleep(0.05)
        self.stop()
        raise RuntimeError("broker failed to become healthy within 15s")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.proc is not None and self.proc.stderr:
            self.proc.stderr.close()
        self.proc = None

    def close(self) -> None:
        self.stop()
        if self._tmp is not None:
            self._tmp.cleanup()

    def req(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = "hub",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        all_headers: dict[str, str] = dict(headers or {})
        bearer = self.hub_token if token == "hub" else token
        if bearer:
            all_headers["Authorization"] = f"Bearer {bearer}"
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            all_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=all_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=15) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, (json.loads(raw) if raw else {})
            except json.JSONDecodeError:
                return exc.code, {"raw": raw}

    def mint_session_cookie(self) -> str:
        if self.cookie:
            return self.cookie
        request = urllib.request.Request(
            f"{self.base}/api/auth/session",
            data=b"{}",
            headers={"Authorization": f"Bearer {self.hub_token}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as resp:
            raw_cookie = resp.headers.get("Set-Cookie") or ""
            self.cookie = raw_cookie.split(";")[0]
            return self.cookie

    def req_as_person(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        cookie = self.mint_session_cookie()
        return self.req(
            method,
            path,
            body,
            token=None,
            headers={"Cookie": cookie, "Origin": self.base},
        )

    def sql_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        con = sqlite3.connect(str(self.db_path))
        try:
            con.execute(sql, params)
            con.commit()
        finally:
            con.close()

    def sql_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        con = sqlite3.connect(str(self.db_path))
        try:
            return list(con.execute(sql, params).fetchall())
        finally:
            con.close()


class PeerActivitySpansTests(unittest.TestCase):
    """Unit + live integration tests for broker/peer_activity_spans.ts."""

    def test_spans_dedup_transitions_restart_gap_rollup_and_honesty(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import {
  ensurePeerActivitySpansSchema,
  recordPeerStateTransition,
  reconcileOpenSpansOnBoot,
  rollupOldSpans,
  summarizePeerActivityWindow,
} from "./broker/peer_activity_spans.ts";

const db = new Database(":memory:");
ensurePeerActivitySpansSchema(db);

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const baseMs = Date.UTC(2026, 11, 20, 0, 0, 0);

// 1) Same-state heartbeat dedup: 25 rapid heartbeats -> strictly 1 row!
for (let i = 0; i < 25; i++) {
  recordPeerStateTransition(db, "bot-a", "working", "reported", baseMs + i * 2_000);
}
const afterRapid = db.query("SELECT * FROM peer_state_spans WHERE peer_id = 'bot-a'").all() as any[];
if (afterRapid.length !== 1) throw new Error(`expected 1 span, got ${afterRapid.length}`);
if (afterRapid[0].last_confirmed_at_ms !== baseMs) throw new Error("expected throttled last_confirmed_at_ms");

// After >= 60s, still 1 row, but last_confirmed_at_ms updates.
recordPeerStateTransition(db, "bot-a", "working", "reported", baseMs + 65_000);
const afterThrottle = db.query("SELECT * FROM peer_state_spans WHERE peer_id = 'bot-a'").all() as any[];
if (afterThrottle.length !== 1) throw new Error(`expected 1 span after throttle, got ${afterThrottle.length}`);
if (afterThrottle[0].last_confirmed_at_ms !== baseMs + 65_000) throw new Error("expected updated last_confirmed_at_ms");

// 2) Exact state transitions: working (2h) -> waiting (1h) -> idle (3h) -> offline (2h)
recordPeerStateTransition(db, "bot-a", "waiting", "reported", baseMs + 2 * HOUR);
recordPeerStateTransition(db, "bot-a", "idle", "reported", baseMs + 3 * HOUR);
recordPeerStateTransition(db, "bot-a", "offline", "system", baseMs + 6 * HOUR);

// 3) Crash / restart gap reconciliation: process restarts 4 hours after last confirmation (at baseMs + 10h)
const bootMs = baseMs + 10 * HOUR;
const rec = reconcileOpenSpansOnBoot(db, bootMs, 90_000);
if (rec.closedCount !== 1 || rec.unknownGapCount !== 1) {
  throw new Error(`unexpected boot reconciliation: ${JSON.stringify(rec)}`);
}
const spansA = db.query("SELECT state, source, started_at_ms, ended_at_ms FROM peer_state_spans WHERE peer_id = 'bot-a' ORDER BY id").all() as any[];
const unknownSpan = spansA.find((s) => s.state === "unknown");
if (!unknownSpan || unknownSpan.source !== "system") throw new Error("expected system unknown gap span");
if (unknownSpan.started_at_ms !== baseMs + 6 * HOUR + 90_000 || unknownSpan.ended_at_ms !== bootMs) {
  throw new Error(`unexpected unknown span bounds: ${JSON.stringify(unknownSpan)}`);
}

// 4) Window clipping & honesty:
// bot-a registered at baseMs; now = bootMs (10h total inside 24h window).
// working=2h, waiting=1h, idle=3h, offline=90s, unknown=rest (~4h - 90s).
// online_observable = 6h -> utilization_pct = round1(2/6*100) = 33.3!
// bot-unmeasured registered 10 days ago with ZERO spans -> utilization_pct MUST be null (NEVER 0)!
// bot-offline-only has 100% offline spans (online_observable=0) -> utilization_pct MUST be null!
recordPeerStateTransition(db, "bot-offline", "offline", "system", baseMs);
const sum24 = summarizePeerActivityWindow({
  db,
  window: "24h",
  nowMs: bootMs,
  peerIds: ["bot-a", "bot-unmeasured", "bot-offline"],
  registeredAtByPeer: new Map([
    ["bot-a", baseMs],
    ["bot-unmeasured", bootMs - 10 * DAY],
    ["bot-offline", baseMs],
  ]),
  orgByPeer: new Map([
    ["bot-a", { id: 1, name: "개발팀" }],
    ["bot-unmeasured", { id: 1, name: "개발팀" }],
    ["bot-offline", { id: null, name: "미배정" }],
  ]),
});
const botA = sum24.by_bot.find((b) => b.peer_id === "bot-a")!;
const botUnm = sum24.by_bot.find((b) => b.peer_id === "bot-unmeasured")!;
const botOff = sum24.by_bot.find((b) => b.peer_id === "bot-offline")!;

if (botA.utilization_pct !== 33.3) throw new Error(`expected bot-a util 33.3, got ${botA.utilization_pct}`);
if (botA.idle_pct !== 30) throw new Error(`expected bot-a idle_pct 30, got ${botA.idle_pct}`);
if (botA.measured !== true) throw new Error("expected bot-a measured=true");
if (botUnm.utilization_pct !== null || botUnm.idle_pct !== null || botUnm.measured !== false || botUnm.coverage_pct !== 0) {
  throw new Error(`unmeasured bot leaked fake values: ${JSON.stringify(botUnm)}`);
}
if (botOff.utilization_pct !== null) {
  throw new Error(`offline-only bot must have utilization_pct=null, got ${botOff.utilization_pct}`);
}
if (sum24.prior_comparison_available !== false || sum24.prior_period.available !== false) {
  throw new Error("expected prior_comparison_available=false when prior window has no history");
}

// 5) Prior-period comparison when prior 24h HAS spans:
const priorStart = bootMs - 2 * DAY;
recordPeerStateTransition(db, "bot-prior", "working", "reported", priorStart);
recordPeerStateTransition(db, "bot-prior", "idle", "reported", priorStart + 12 * HOUR); // 50% in prior 24h
recordPeerStateTransition(db, "bot-prior", "working", "reported", bootMs - DAY);
recordPeerStateTransition(db, "bot-prior", "idle", "reported", bootMs - 6 * HOUR); // 75% in current 24h
const sumPrior = summarizePeerActivityWindow({
  db,
  window: "24h",
  nowMs: bootMs,
  peerIds: ["bot-prior"],
  registeredAtByPeer: new Map([["bot-prior", priorStart]]),
  orgByPeer: new Map([["bot-prior", { id: 1, name: "개발팀" }]]),
});
if (sumPrior.prior_comparison_available !== true) throw new Error("expected prior_comparison_available=true");
if (sumPrior.utilization_pct !== 75 || sumPrior.prior_period.utilization_pct !== 50 || sumPrior.prior_period.delta_utilization_pp !== 25) {
  throw new Error(`unexpected prior delta: ${JSON.stringify(sumPrior.prior_period)} / cur=${sumPrior.utilization_pct}`);
}

// 6) Rollup closed spans older than 35 days into peer_state_daily:
const oldStart = bootMs - 40 * DAY;
recordPeerStateTransition(db, "bot-old", "working", "reported", oldStart);
recordPeerStateTransition(db, "bot-old", "idle", "reported", oldStart + 5 * HOUR);
// Close the second span 39 days ago too
db.run("UPDATE peer_state_spans SET ended_at_ms = ? WHERE peer_id = 'bot-old' AND ended_at_ms IS NULL", [oldStart + 8 * HOUR]);
const rolled = rollupOldSpans(db, bootMs, 35);
if (rolled.rolledUpSpans !== 2) throw new Error(`expected 2 rolled-up spans, got ${JSON.stringify(rolled)}`);
const remainingOld = db.query("SELECT COUNT(*) AS n FROM peer_state_spans WHERE peer_id = 'bot-old'").get() as any;
if (remainingOld.n !== 0) throw new Error("expected old spans pruned after rollup");
const dailySum = db.query("SELECT state, SUM(duration_ms) AS ms FROM peer_state_daily WHERE peer_id = 'bot-old' GROUP BY state").all() as any[];
const workDaily = dailySum.find((r) => r.state === "working")?.ms;
if (workDaily !== 5 * HOUR) throw new Error(`expected 5h daily working rollup, got ${workDaily}`);

console.log(JSON.stringify({ ok: true }));
"""
        proc = subprocess.run(
            ["bun", "-e", script],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, f"bun unit test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        self.assertIn('"ok":true', proc.stdout)

    def test_live_broker_restart_reconciles_open_span_and_dedups_activity(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "restart_spans.db"

        h1 = BrokerHarness(db_path=db_path)
        h1.start()
        try:
            st, reg = h1.req("POST", "/register", {
                "pid": 51001, "cwd": "/tmp", "git_root": None, "tty": None,
                "summary": "Worker", "logical_name": "SpanBot",
            })
            self.assertEqual(st, 200, reg)
            bot_id = reg["id"]

            # Send 8 identical working reports rapidly -> must NOT explode rows!
            for _ in range(8):
                st, _ = h1.req("POST", "/activity", {"id": bot_id, "activity": "working", "activity_detail": "build"})
                self.assertEqual(st, 200)

            rows = h1.sql_all(
                "SELECT state, source, ended_at_ms FROM peer_state_spans WHERE peer_id = ? ORDER BY id",
                (bot_id,),
            )
            working_rows = [r for r in rows if r[0] == "working"]
            self.assertEqual(len(working_rows), 1, f"expected deduped 1 working span, got {rows}")
            self.assertIsNone(working_rows[0][2])
        finally:
            h1.stop()

        # Simulate a 2-hour crash outage by backdating started_at_ms & last_confirmed_at_ms
        two_hours_ago_ms = int(time.time() * 1000) - 2 * 3_600_000
        con = sqlite3.connect(str(db_path))
        try:
            con.execute(
                "UPDATE peer_state_spans SET started_at_ms = ?, last_confirmed_at_ms = ? WHERE peer_id = ? AND ended_at_ms IS NULL",
                (two_hours_ago_ms - 600_000, two_hours_ago_ms, bot_id),
            )
            con.commit()
        finally:
            con.close()

        # Restart broker on same DB -> must close stale open span and record `unknown` restart gap
        h2 = BrokerHarness(db_path=db_path)
        h2.start()
        try:
            spans = h2.sql_all(
                "SELECT state, source, started_at_ms, ended_at_ms FROM peer_state_spans WHERE peer_id = ? ORDER BY id",
                (bot_id,),
            )
            unknown_spans = [s for s in spans if s[0] == "unknown" and s[1] == "system"]
            self.assertEqual(len(unknown_spans), 1, f"expected 1 restart unknown gap span, got {spans}")
            self.assertIsNotNone(unknown_spans[0][3])
            self.assertGreater(unknown_spans[0][3] - unknown_spans[0][2], 3_600_000)
        finally:
            h2.stop()


class SeparatedMessageQueuesTests(unittest.TestCase):
    """Tests 443 human unread + bot delivery + legacy orphan separation & safe ack/retry."""

    def setUp(self) -> None:
        self.h = BrokerHarness()
        self.h.start()
        self.addCleanup(self.h.close)

        # Create human operator peer + 3 bots (online, offline-no-hook, offline-with-hook)
        st, human = self.h.req("POST", "/api/peers", {"alias": "대표님", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        self.human_id = str(human["id"])

        st, b_on = self.h.req("POST", "/register", {
            "pid": 52001, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Online Bot", "logical_name": "OnlineBot",
        })
        self.assertEqual(st, 200, b_on)
        self.bot_online = str(b_on["id"])

        st, b_off = self.h.req("POST", "/api/peers", {"alias": "OfflineBot", "summary": "Offline worker"})
        self.assertEqual(st, 201, b_off)
        self.bot_offline = str(b_off["id"])

        # Issue per-peer token for OnlineBot to verify 403 boundaries
        st, tok = self.h.req("POST", f"/api/peers/{self.bot_online}/tokens", {"label": "bot-test"})
        self.assertEqual(st, 201, tok)
        self.bot_token = str(tok["token"])

        # Create 2 named group rooms
        for room_id, name in [("grp:exec-ops", "운영실"), ("grp:sales", "영업실")]:
            self.h.sql_exec(
                "INSERT OR IGNORE INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at) VALUES (?, ?, '[]', 0, 0, ?, ?)",
                (room_id, name, _iso(datetime.now(timezone.utc)), _iso(datetime.now(timezone.utc))),
            )

    def test_443_human_unread_bot_delivery_and_orphan_separation(self) -> None:
        now = datetime.now(timezone.utc)
        rooms = ["grp:exec-ops", "grp:sales", f"direct:{self.bot_online}", "task:901"]

        # Seed 443 human unread messages across 4 rooms with varied timestamps & original room_ids
        con = sqlite3.connect(str(self.h.db_path))
        human_msg_ids: list[int] = []
        action_room_ids: list[int] = []
        info_room_ids: list[int] = []
        try:
            for i in range(443):
                room_id = rooms[i % 4]
                sent_at = _iso(now - timedelta(minutes=450 - i))
                if i == 10:
                    text = "[승인요청] 예산 집행 확인 부탁드립니다"
                elif i == 22:
                    text = "[결정 필요] 이번 주 배포 일정 확정"
                else:
                    text = f"정기 보고 #{i + 1} — 참고 공유"
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, ?, 'peer', ?)",
                    (self.bot_online, self.human_id, text, sent_at, "OnlineBot", room_id),
                )
                mid = int(cur.lastrowid)
                human_msg_ids.append(mid)
                if room_id == "grp:sales":
                    if i in (10, 22):
                        action_room_ids.append(mid)
                    else:
                        info_room_ids.append(mid)

            # Link one message in grp:sales to a real pending human_approvals row
            approval_msg_id = info_room_ids.pop(0)
            action_room_ids.append(approval_msg_id)
            cur = con.execute(
                """INSERT INTO human_approvals
                   (requester_id, requester_alias, target_human_id, source_room_id, title, summary, status, source_message_id, relay_message_id, created_at)
                   VALUES (?, 'OnlineBot', ?, 'grp:sales', '계약서 최종 승인', '검토 요청', 'pending', ?, ?, ?)""",
                (self.bot_online, self.human_id, approval_msg_id, approval_msg_id, _iso(now)),
            )
            approval_id = int(cur.lastrowid)

            # Seed 7 undelivered messages to OnlineBot + 5 to OfflineBot = 12 bot delivery rows
            bot_msg_ids: list[int] = []
            for j in range(7):
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표님', 'peer', ?)",
                    (self.human_id, self.bot_online, f"온라인 봇 지시 #{j}", _iso(now - timedelta(minutes=20 - j)), f"direct:{self.bot_online}"),
                )
                bot_msg_ids.append(int(cur.lastrowid))
            for j in range(5):
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표님', 'peer', ?)",
                    (self.human_id, self.bot_offline, f"오프라인 봇 지시 #{j}", _iso(now - timedelta(minutes=30 - j)), f"direct:{self.bot_offline}"),
                )
                bot_msg_ids.append(int(cur.lastrowid))

            # Seed 5 legacy orphan 'dashboard' rows + 2 unknown/deleted recipient orphan rows = 7 orphans
            orphan_msg_ids: list[int] = []
            for k in range(5):
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, 'dashboard', ?, ?, 0, 'OnlineBot', 'peer', ?)",
                    (self.bot_online, f"레거시 대시보드 메시지 #{k}", _iso(now - timedelta(hours=5 - k)), f"direct:{self.bot_online}"),
                )
                orphan_msg_ids.append(int(cur.lastrowid))
            for k in range(2):
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, 'deleted-legacy-bot', ?, ?, 0, '대표님', 'peer', 'direct:deleted-legacy-bot')",
                    (self.human_id, f"삭제된 봇 고아 메시지 #{k}", _iso(now - timedelta(hours=2 - k))),
                )
                orphan_msg_ids.append(int(cur.lastrowid))
            con.commit()
        finally:
            con.close()

        # 1) Verify GET /api/queues/human-unread returns exact total=443 with preserved room_id & message_id
        st, page1 = self.h.req("GET", "/api/queues/human-unread?limit=50&offset=0")
        self.assertEqual(st, 200, page1)
        self.assertEqual(page1["total"], 443)
        self.assertEqual(page1["server_total"], 443)
        self.assertEqual(page1["human_peer_id"], self.human_id)
        self.assertEqual(len(page1["items"]), 50)
        self.assertEqual(page1["action_count"] + page1["info_count"], 443)
        self.assertGreaterEqual(page1["action_count"], 3)
        self.assertEqual(len(page1["by_room"]), 4)
        self.assertEqual(sum(r["count"] for r in page1["by_room"]), 443)

        # Last page pagination check (offset 400 -> 43 items)
        st, last_page = self.h.req("GET", "/api/queues/human-unread?limit=50&offset=400")
        self.assertEqual(st, 200, last_page)
        self.assertEqual(last_page["total"], 443)
        self.assertEqual(len(last_page["items"]), 43)
        for item in page1["items"] + last_page["items"]:
            self.assertIn(item["message_id"], human_msg_ids)
            self.assertIn(item["room_id"], rooms)

        # 2) Verify GET /api/queues/bot-delivery strictly separates 12 bot rows + 7 orphan rows
        st, bot_q = self.h.req("GET", "/api/queues/bot-delivery")
        self.assertEqual(st, 200, bot_q)
        self.assertEqual(bot_q["total"], 12)
        self.assertEqual(bot_q["online_bot_stuck_total"], 7)
        self.assertEqual(bot_q["offline_bot_queued_total"], 5)
        self.assertEqual(bot_q["orphan_total"], 7)
        self.assertEqual(len(bot_q["orphans"]), 7)
        orphan_targets = {o["to_id"] for o in bot_q["orphans"]}
        self.assertEqual(orphan_targets, {"dashboard", "deleted-legacy-bot"})
        by_bot = {b["bot_id"]: b for b in bot_q["by_bot"]}
        self.assertEqual(by_bot[self.bot_online]["count"], 7)
        self.assertTrue(by_bot[self.bot_online]["can_retry"])
        self.assertEqual(by_bot[self.bot_offline]["count"], 5)
        self.assertFalse(by_bot[self.bot_offline]["can_retry"])

        # 3) Permission & safety guard checks on ack
        st, _ = self.h.req("POST", "/api/queues/human-unread/ack", {"message_ids": human_msg_ids[:5]})
        self.assertEqual(st, 400, "ack without confirm:true must be rejected")
        st, _ = self.h.req("POST", "/api/queues/human-unread/ack", {"confirm": False, "message_ids": human_msg_ids[:5]})
        self.assertEqual(st, 400, "ack with confirm:false must be rejected")
        st, _ = self.h.req(
            "POST", "/api/queues/human-unread/ack",
            {"confirm": True, "message_ids": human_msg_ids[:5]},
            token=self.bot_token,
        )
        self.assertEqual(st, 403, "bot peer token must be rejected on human-unread ack")

        # Passing bot & orphan message_ids into human-unread ack MUST NOT mutate them!
        st, cross_ack = self.h.req(
            "POST", "/api/queues/human-unread/ack",
            {"confirm": True, "message_ids": bot_msg_ids + orphan_msg_ids},
        )
        self.assertEqual(st, 200, cross_ack)
        self.assertEqual(cross_ack["acked_count"], 0)
        self.assertEqual(cross_ack["remaining_total"], 443)

        # 4) Room-scoped ack with default scope='info_only' preserves action-required messages & approvals!
        st, room_ack = self.h.req(
            "POST", "/api/queues/human-unread/ack",
            {"confirm": True, "room_id": "grp:sales"},
        )
        self.assertEqual(st, 200, room_ack)
        self.assertEqual(room_ack["acked_count"], len(info_room_ids))
        # Approval row MUST still be pending and approval message MUST still be unread!
        appr_status = self.h.sql_all("SELECT status FROM human_approvals WHERE id = ?", (approval_id,))[0][0]
        self.assertEqual(appr_status, "pending")
        appr_delivered = self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (approval_msg_id,))[0][0]
        self.assertEqual(appr_delivered, 0)

        # 5) Bulk ack of >100 message_ids (all 443 IDs in one call!) without HTTP 400
        expected_remaining_before_bulk = room_ack["remaining_total"]
        self.assertGreater(expected_remaining_before_bulk, 250)
        st, bulk_ack = self.h.req(
            "POST", "/api/queues/human-unread/ack",
            {"confirm": True, "message_ids": human_msg_ids},
        )
        self.assertEqual(st, 200, bulk_ack)
        self.assertEqual(bulk_ack["acked_count"], expected_remaining_before_bulk)
        self.assertEqual(bulk_ack["remaining_total"], 0)

        # Duplicate re-ack MUST be idempotent (HTTP 200, acked_count == 0)
        st, dup_ack = self.h.req(
            "POST", "/api/queues/human-unread/ack",
            {"confirm": True, "message_ids": human_msg_ids[:150]},
        )
        self.assertEqual(st, 200, dup_ack)
        self.assertEqual(dup_ack["acked_count"], 0)
        self.assertEqual(dup_ack["remaining_total"], 0)

        # All 443 human messages MUST still exist intact in DB, approval STILL pending,
        # bot delivery (12) and orphan (7) STILL untouched (delivered=0)!
        total_msgs = self.h.sql_all("SELECT COUNT(*) FROM messages")[0][0]
        self.assertEqual(total_msgs, 443 + 12 + 7)
        appr_status_after = self.h.sql_all("SELECT status FROM human_approvals WHERE id = ?", (approval_id,))[0][0]
        self.assertEqual(appr_status_after, "pending")
        bot_still_pending = self.h.sql_all(
            "SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id IN (?, ?)",
            (self.bot_online, self.bot_offline),
        )[0][0]
        self.assertEqual(bot_still_pending, 12)
        orphans_still_pending = self.h.sql_all(
            "SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id IN ('dashboard', 'deleted-legacy-bot')",
        )[0][0]
        self.assertEqual(orphans_still_pending, 7)

        # Audit log written to activity_events with kind='queue_ack'
        audits = self.h.sql_all("SELECT kind, summary, payload_json FROM activity_events WHERE kind = 'queue_ack'")
        self.assertGreaterEqual(len(audits), 2)

        # 6) Bot delivery retry: policy-checked & NEVER force-marks delivered=1
        st, _ = self.h.req("POST", f"/api/queues/bot-delivery/{self.bot_online}/retry", {})
        self.assertEqual(st, 400, "retry without confirm:true must be 400")
        st, _ = self.h.req("POST", f"/api/queues/bot-delivery/{self.human_id}/retry", {"confirm": True})
        self.assertEqual(st, 400, "retry targeting human peer must be 400")
        st, _ = self.h.req("POST", f"/api/queues/bot-delivery/{self.bot_online}/retry", {"confirm": True}, token=self.bot_token)
        self.assertEqual(st, 403, "bot peer token cannot call retry")

        st, nudge_res = self.h.req("POST", f"/api/queues/bot-delivery/{self.bot_online}/retry", {"confirm": True})
        self.assertEqual(st, 200, nudge_res)
        self.assertEqual(nudge_res["action"], "nudged")
        self.assertEqual(nudge_res["pending_count"], 7)

        st, off_res = self.h.req("POST", f"/api/queues/bot-delivery/{self.bot_offline}/retry", {"confirm": True})
        self.assertEqual(st, 200, off_res)
        self.assertEqual(off_res["action"], "offline_deferred")
        self.assertEqual(off_res["pending_count"], 5)

        # Confirm retry NEVER marked delivered=1
        bot_still_pending_after_retry = self.h.sql_all(
            "SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id IN (?, ?)",
            (self.bot_online, self.bot_offline),
        )[0][0]
        self.assertEqual(bot_still_pending_after_retry, 12)

    def test_hardened_messages_read_chunks_over_100_and_enforces_scope(self) -> None:
        now = datetime.now(timezone.utc)
        con = sqlite3.connect(str(self.h.db_path))
        human_ids: list[int] = []
        try:
            for i in range(135):
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (self.bot_online, self.human_id, f"batch {i}", _iso(now - timedelta(seconds=200 - i)), f"direct:{self.bot_online}"),
                )
                human_ids.append(int(cur.lastrowid))
            cur = con.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, 'for bot', ?, 0, ?)",
                (self.human_id, self.bot_online, _iso(now), f"direct:{self.bot_online}"),
            )
            bot_msg_id = int(cur.lastrowid)
            con.commit()
        finally:
            con.close()

        # Bot peer token CANNOT read-ack human messages!
        st, bot_attempt = self.h.req("POST", "/api/messages/read", {"ids": human_ids[:10]}, token=self.bot_token)
        self.assertEqual(st, 200, bot_attempt)
        self.assertEqual(bot_attempt["marked"], 0)

        # Human cookie session calling /api/messages/read with >100 IDs + a bot message ID:
        # Marks all 135 human messages cleanly without 400 and skips the bot message!
        st, res = self.h.req_as_person("POST", "/api/messages/read", {"ids": human_ids + [bot_msg_id]})
        self.assertEqual(st, 200, res)
        self.assertEqual(res["marked"], 135)
        bot_delivered = self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (bot_msg_id,))[0][0]
        self.assertEqual(bot_delivered, 0)


class ExecutiveOverviewAndDualLinkMatrixTests(unittest.TestCase):
    """Tests empty-state honesty, dual-link Org × Business matrix, native measure windows, and auth."""

    def setUp(self) -> None:
        self.h = BrokerHarness()
        self.h.start()
        self.addCleanup(self.h.close)

    def test_empty_db_honest_defaults_and_bot_token_403(self) -> None:
        st, overview = self.h.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st, 200, overview)
        self.assertEqual(overview["window"], "7d")
        self.assertEqual(overview["financial_summary"]["revenue_cost_profit"]["status"], "unlinked")
        self.assertEqual(overview["operations"]["last_24h"]["cost_budget"]["status"], "unmeasured")
        self.assertIsNone(overview["operations"]["last_24h"]["delivery_rate_pct"])
        self.assertFalse(overview["activity_time"]["has_history"])
        self.assertIsNone(overview["activity_time"]["utilization_pct"])
        self.assertIsNone(overview["kpis"]["tasks"]["completion_rate_pct"])
        self.assertEqual(overview["kpis"]["ceo_decisions"]["total"], 0)
        self.assertEqual(overview["matrix"]["unlinked_summary"]["total_unlinked_active"], 0)

        # Invalid window param rejected cleanly with 400
        st, _ = self.h.req("GET", "/api/executive-overview?window=99d")
        self.assertEqual(st, 400)

        # Register a bot and verify its per-peer token is rejected with 403 on all executive/queue routes
        st, bot = self.h.req("POST", "/register", {
            "pid": 53001, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Probe", "logical_name": "ProbeBot",
        })
        self.assertEqual(st, 200, bot)
        st, tok = self.h.req("POST", f"/api/peers/{bot['id']}/tokens", {"label": "probe"})
        self.assertEqual(st, 201, tok)
        bot_token = str(tok["token"])

        for method, path, body in [
            ("GET", "/api/executive-overview", None),
            ("GET", "/api/queues/human-unread", None),
            ("GET", "/api/queues/bot-delivery", None),
            ("POST", "/api/queues/human-unread/ack", {"confirm": True, "message_ids": [1]}),
            ("POST", f"/api/queues/bot-delivery/{bot['id']}/retry", {"confirm": True}),
        ]:
            code, payload = self.h.req(method, path, body, token=bot_token)
            self.assertEqual(code, 403, f"expected 403 for bot token on {method} {path}, got {code}: {payload}")

    def test_dual_link_org_business_matrix_and_native_measure_windows(self) -> None:
        # Setup human + 4 bots:
        # bot_dev: exclusively in org_dev
        # bot_shared: in BOTH org_dev AND org_growth (ambiguous!)
        # bot_free: in NO org
        st, human = self.h.req("POST", "/api/peers", {"alias": "대표", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        human_id = str(human["id"])

        def reg_bot(name: str, pid: int) -> str:
            s, r = self.h.req("POST", "/register", {
                "pid": pid, "cwd": "/tmp", "git_root": None, "tty": None,
                "summary": name, "logical_name": name,
            })
            self.assertEqual(s, 200, r)
            return str(r["id"])

        bot_dev = reg_bot("DevBot", 54001)
        bot_shared = reg_bot("SharedBot", 54002)
        bot_free = reg_bot("FreeBot", 54003)

        # Backdate bot_free registered_at to 10 days ago and delete its boot span so it has NO span history,
        # then send 15 messages from it -> must STILL have utilization_pct=None (never estimated from messages!)
        ten_days_ago = _iso(datetime.now(timezone.utc) - timedelta(days=10))
        self.h.sql_exec("UPDATE peers SET registered_at = ? WHERE id = ?", (ten_days_ago, bot_free))
        self.h.sql_exec("DELETE FROM peer_state_spans WHERE peer_id = ?", (bot_free,))
        for idx in range(15):
            self.h.req("POST", "/api/messages", {
                "from_id": bot_free, "to_id": human_id, "text": f"메시지 {idx}",
            })

        # Create explicit org units & business units via company API (as signed-in person)
        st, u_org_dev = self.h.req_as_person("POST", "/api/hubbot/company/units", {
            "name": "개발조직", "unit_kind": "org", "goal": "안정적 제품 개발",
            "roles": {"lead": bot_dev, "support": bot_shared},
        })
        self.assertEqual(st, 200, u_org_dev)
        org_dev_id = int(u_org_dev["unit"]["id"])
        self.assertEqual(u_org_dev["unit"]["unit_kind"], "org")

        st, u_org_growth = self.h.req_as_person("POST", "/api/hubbot/company/units", {
            "name": "성장조직", "unit_kind": "org", "goal": "고객 확보",
            "roles": {"lead": bot_shared},
        })
        self.assertEqual(st, 200, u_org_growth)
        org_growth_id = int(u_org_growth["unit"]["id"])

        # Updating org_dev without unit_kind must preserve unit_kind='org'
        st, u_org_dev_upd = self.h.req_as_person("POST", "/api/hubbot/company/units", {
            "id": org_dev_id, "goal": "안정적 제품 개발 v2",
        })
        self.assertEqual(st, 200, u_org_dev_upd)
        self.assertEqual(u_org_dev_upd["unit"]["unit_kind"], "org")

        # Business A (native measure window='28d') and Business B (native measure window='total')
        st, u_biz_a = self.h.req_as_person("POST", "/api/hubbot/company/units", {
            "name": "SaaS 구독사업", "unit_kind": "business", "goal": "유료 고객 확대",
            "measures": [{
                "name": "월간 활성 유료 고객", "unit": "명", "kind": "result",
                "better": "up", "window": "28d", "source": "bot", "reader_bot_id": bot_dev, "target": 100,
            }],
        })
        self.assertEqual(st, 200, u_biz_a)
        biz_a_id = int(u_biz_a["unit"]["id"])
        biz_a_measure_id = int(u_biz_a["unit"]["measures"][0]["id"])

        st, u_biz_b = self.h.req_as_person("POST", "/api/hubbot/company/units", {
            "name": "커뮤니티 사업", "unit_kind": "business", "goal": "누적 가입자 성장",
            "measures": [{
                "name": "누적 가입자", "unit": "명", "kind": "result",
                "better": "up", "window": "total", "source": "bot", "reader_bot_id": bot_shared, "target": 500,
            }],
        })
        self.assertEqual(st, 200, u_biz_b)
        biz_b_id = int(u_biz_b["unit"]["id"])

        # Add a real reading for Business A
        st, _ = self.h.req_as_person("POST", "/api/hubbot/company/readings", {
            "measure_id": biz_a_measure_id, "value": 42, "note": "장부 확인", "source_ref": "ledger:1",
        })
        self.assertEqual(st, 201)

        # Validation: swapping org_unit_id / business_unit_id kinds MUST be rejected with 400!
        st, _ = self.h.req("POST", "/api/tasks", {
            "title": "잘못된 조직 연결", "assignees": [bot_dev], "org_unit_id": biz_a_id,
        })
        self.assertEqual(st, 400)
        st, _ = self.h.req("POST", "/api/tasks", {
            "title": "잘못된 사업 연결", "assignees": [bot_dev], "business_unit_id": org_dev_id,
        })
        self.assertEqual(st, 400)

        # Case 1: Both explicit org_unit_id + business_unit_id -> in (org_dev, biz_a)
        st, t1 = self.h.req("POST", "/api/tasks", {
            "title": "Case 1 explicit both", "status": "in_progress", "assignees": [bot_free],
            "org_unit_id": org_dev_id, "business_unit_id": biz_a_id,
        })
        self.assertEqual(st, 201, t1)
        t1_id = int(t1["task"]["id"])
        self.assertEqual(t1["task"]["org_unit_id"], org_dev_id)
        self.assertEqual(t1["task"]["business_unit_id"], biz_a_id)

        # Case 1b: Explicit business_unit_id + bot_dev uniquely in org_dev -> in (org_dev, biz_a)
        st, t1b = self.h.req("POST", "/api/tasks", {
            "title": "Case 1b unique bot org + explicit biz", "status": "queued", "assignees": [bot_dev],
            "business_unit_id": biz_a_id,
        })
        self.assertEqual(st, 201, t1b)
        t1b_id = int(t1b["task"]["id"])

        # Case 2a: Only business_unit_id + unassigned bot (bot_free) -> missing_org_count!
        st, t2a = self.h.req("POST", "/api/tasks", {
            "title": "Case 2a biz only unassigned bot", "status": "in_progress", "assignees": [bot_free],
            "business_unit_id": biz_a_id,
        })
        self.assertEqual(st, 201, t2a)

        # Case 2b: Only business_unit_id + multi-org bot (bot_shared in 2 orgs) -> NEVER inferred -> missing_org_count!
        st, t2b = self.h.req("POST", "/api/tasks", {
            "title": "Case 2b biz only multi-org bot", "status": "in_progress", "assignees": [bot_shared],
            "business_unit_id": biz_b_id,
        })
        self.assertEqual(st, 201, t2b)

        # Case 3: Only org_unit_id (no business link) -> missing_business_count!
        st, t3 = self.h.req("POST", "/api/tasks", {
            "title": "Case 3 org only", "status": "review", "assignees": [bot_free],
            "org_unit_id": org_growth_id,
        })
        self.assertEqual(st, 201, t3)

        # Case 4: Neither org nor business link -> missing_both_count!
        st, t4 = self.h.req("POST", "/api/tasks", {
            "title": "Case 4 neither linked", "status": "queued", "assignees": [bot_free],
        })
        self.assertEqual(st, 201, t4)

        # Also create 1 pending approval so decisions sorting & SSOT are exercised
        st, appr = self.h.req("POST", "/api/approvals", {
            "requester_id": bot_dev, "title": "프로덕션 배포 승인", "summary": "v4 백엔드 배포",
        })
        self.assertEqual(st, 201, appr)

        # Query across ALL 3 windows (24h, 7d, 30d) and verify:
        for win in ("24h", "7d", "30d"):
            st, ov = self.h.req("GET", f"/api/executive-overview?window={win}")
            self.assertEqual(st, 200, ov)
            self.assertEqual(ov["window"], win)
            self.assertEqual(ov["activity_time"]["window"], win)

            # Native business measure windows MUST stay intact regardless of top-level window toggle!
            biz_map = {b["id"]: b for b in ov["businesses"]}
            self.assertEqual(biz_map[biz_a_id]["measure_window"], "28d")
            self.assertEqual(biz_map[biz_a_id]["current_value"], 42)
            self.assertEqual(biz_map[biz_b_id]["measure_window"], "total")
            self.assertIsNone(biz_map[biz_b_id]["current_value"])
            self.assertEqual(biz_map[biz_b_id]["status"], "unmeasured")

            # Verify Dual-Link Matrix exact counts:
            mat = ov["matrix"]
            dev_row = next(r for r in mat["rows"] if r["org_id"] == org_dev_id)
            dev_biz_a = next(c for c in dev_row["cells"] if c["business_id"] == biz_a_id)
            dev_biz_b = next(c for c in dev_row["cells"] if c["business_id"] == biz_b_id)
            growth_row = next(r for r in mat["rows"] if r["org_id"] == org_growth_id)
            growth_biz_a = next(c for c in growth_row["cells"] if c["business_id"] == biz_a_id)
            growth_biz_b = next(c for c in growth_row["cells"] if c["business_id"] == biz_b_id)

            self.assertEqual(sorted(dev_biz_a["task_ids"]), sorted([t1_id, t1b_id]))
            self.assertEqual(dev_biz_a["active_tasks"], 2)
            self.assertEqual(dev_biz_b["active_tasks"], 0)
            self.assertEqual(growth_biz_a["active_tasks"], 0)
            self.assertEqual(growth_biz_b["active_tasks"], 0)

            unlinked = mat["unlinked_summary"]
            self.assertEqual(unlinked["missing_org_count"], 2)       # t2a + t2b
            self.assertEqual(unlinked["missing_business_count"], 1)  # t3
            self.assertEqual(unlinked["missing_both_count"], 1)      # t4
            self.assertEqual(unlinked["total_unlinked_active"], 4)

            # Verify bot_free with 15 messages but ZERO spans has utilization_pct=None (zero estimation!)
            free_act = next(b for b in ov["activity_time"]["by_bot"] if b["peer_id"] == bot_free)
            self.assertIsNone(free_act["utilization_pct"])
            self.assertFalse(free_act["measured"])

            # Verify decisions SSOT & severity ordering (approval before review_due)
            self.assertEqual(ov["kpis"]["ceo_decisions"]["total"], len(ov["decisions"]))
            self.assertGreaterEqual(len(ov["decisions"]), 2)
            self.assertEqual(ov["decisions"][0]["category"], "approval")

            # Verify operations separates live snapshot vs rolling last_24h
            self.assertIn("at", ov["operations"]["snapshot"])
            self.assertEqual(ov["operations"]["last_24h"]["window_hours"], 24)
            self.assertEqual(ov["operations"]["last_24h"]["cost_budget"]["status"], "unmeasured")

        # PATCH task t2a to link org_unit_id -> moves it from missing_org_count into (org_growth, biz_a)
        st, patched = self.h.req("PATCH", f"/api/tasks/{t2a['task']['id']}", {"org_unit_id": org_growth_id})
        self.assertEqual(st, 200, patched)
        self.assertEqual(patched["org_unit_id"], org_growth_id)
        st, ov_after = self.h.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st, 200, ov_after)
        self.assertEqual(ov_after["matrix"]["unlinked_summary"]["missing_org_count"], 1)
        growth_row = next(r for r in ov_after["matrix"]["rows"] if r["org_id"] == org_growth_id)
        growth_biz_a = next(c for c in growth_row["cells"] if c["business_id"] == biz_a_id)
        self.assertEqual(growth_biz_a["active_tasks"], 1)


if __name__ == "__main__":
    unittest.main()
