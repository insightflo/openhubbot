"""Tests for Issue #215 / PR #527 P1 Zero-Loss Safety Fix:
Fail-safe opt-in Bot Outbox Quarantine, Recoverable Quarantine Buffer,
Legacy Client Bounded Batch Drain, and Legacy Orphan Dismiss.

Covers:
1. Test A (Default Off): With default env (TTL=0, MAX=0), zero automatic quarantine
   occurs even for >25h or >50 messages.
2. Test B (25h CEO Directive Preserved): With PEERS_BOT_OUTBOX_TTL_HOURS=24, a
   25-hour-old CEO instruction to an offline bot is STILL delivered on reconnect
   (never quarantined), while a 25-hour-old non-critical bot ping moves to
   recoverable `quarantined_expired` (`delivered=0`, ZERO `message_delivered` SSE).
3. Test C (51st Important Message Preserved): With PEERS_BOT_OUTBOX_MAX_PER_BOT=50,
   51 important messages (CEO/approval/reply/task) to an offline bot are ALL
   preserved & delivered on reconnect (never dropped), while excess non-critical
   bot pings move to recoverable `quarantined_overflow` (`delivered=0`, ZERO
   `message_delivered` SSE). Also verifies degraded online vs healthy online bot.
4. Test D (Recoverable Quarantine Restore & Explicit Cancel): Quarantined item
   returns exact original text in GET /api/queues/bot-delivery, can be restored
   via POST /api/queues/bot-delivery/quarantine/restore (`delivery_state='restored_pending'`,
   `delivered=0`) and then actually polled/delivered by the bot (`delivered=1, delivery_state='delivered'`),
   OR explicitly cancelled via POST /api/queues/bot-delivery/quarantine/dismiss
   (`delivered=0, delivery_state='dismissed'`) with ZERO `message_delivered` SSE.
5. Test E (Legacy Client Bounded Poll Without Cursor): 45 undelivered messages
   under default PEERS_POLL_DEFAULT_LIMIT=20 polled repeatedly WITHOUT `limit`
   or `after_id` (`mark_delivered: true`) -> 20 (has_more=true, remaining=25),
   20 (has_more=true, remaining=5), 5 (has_more=false, remaining=0) -> 45/45 in
   exact ascending order, 0 lost, 0 duplicates.
6. Orphan dismiss guards, selective/all dismiss, history preservation, and ZERO
   `message_delivered` SSE events (`delivered=0, delivery_state='dismissed'`).
7. Heartbeat-first reconnect pre-sweep and PEERS_POLL_DEFAULT_LIMIT=0 opt-out.
8. Legacy DB schema upgrade migration without `delivery_state` column.
9. Durable `restored_pending` across >220 activity events + broker restart.
10. Untrusted `[heartbeat]` natural-language & forged client trace protection.
11. Terminal cancel (`delivered=0, delivery_state='dismissed'`) vs real ACK (`delivered=1`)
    across `/poll-messages`, MCP `check_inbox`/`ack_inbox`, re-registered peers,
    `delivery_rate`, executive overview stats, and unanswered tracking.
12. Rollback-compatibility preflight (`GET /api/queues/rollback-readiness` & `scripts/outbox_rollback_preflight.py`
    `check`/`seal`/`unseal`) and `outbox_rollback_fence` roundtrip with post-seal inserts.
13. Web dashboard orphan dismiss + quarantine restore/dismiss UI contract & UI Gate hygiene.
"""

from __future__ import annotations

import http.client
import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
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


class SseEventCapture:
    """Captures SSE events from `/api/stream` so tests can assert exact SSE emissions."""

    def __init__(self, port: int, token: str) -> None:
        self.port = port
        self.token = token
        self.events: list[tuple[str, dict[str, Any]]] = []
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._conn: http.client.HTTPConnection | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        if not self._ready.wait(timeout=5.0):
            raise RuntimeError("SSE stream failed to deliver initial snapshot within 5s")

    def stop(self) -> None:
        self._stop.set()
        conn = self._conn
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        self._thread.join(timeout=2.0)

    def _run(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=1.0)
        self._conn = conn
        try:
            conn.request("GET", "/api/stream", headers={"Authorization": f"Bearer {self.token}"})
            resp = conn.getresponse()
            ev_name = "message"
            data_lines: list[str] = []
            while not self._stop.is_set():
                try:
                    raw = resp.fp.readline()
                except socket.timeout:
                    continue
                except Exception:
                    break
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line == "":
                    if data_lines:
                        raw_data = "\n".join(data_lines)
                        try:
                            payload = json.loads(raw_data)
                        except json.JSONDecodeError:
                            payload = {"raw": raw_data}
                        with self._lock:
                            self.events.append((ev_name, payload))
                        if ev_name == "snapshot":
                            self._ready.set()
                    ev_name = "message"
                    data_lines = []
                elif line.startswith("event:"):
                    ev_name = line[len("event:"):].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[len("data:"):].strip())
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def delivered_events(self) -> list[dict[str, Any]]:
        with self._lock:
            return [payload for name, payload in self.events if name == "message_delivered"]

    def delivered_ids(self) -> list[int]:
        out: list[int] = []
        for payload in self.delivered_events():
            for mid in payload.get("ids", []):
                out.append(int(mid))
        return out

    def wait_for_delivered_ids(self, expected: set[int], timeout: float = 3.0) -> list[int]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            seen = set(self.delivered_ids())
            if expected.issubset(seen):
                return self.delivered_ids()
            time.sleep(0.05)
        return self.delivered_ids()


class OutboxBrokerHarness:
    def __init__(self, db_path: Path | None = None, extra_env: dict[str, str] | None = None) -> None:
        self._tmp = tempfile.TemporaryDirectory() if db_path is None else None
        self.db_path = db_path or (Path(self._tmp.name) / "peers.db")
        self.port = _free_port()
        self.hub_token = secrets.token_hex(24)
        self.base = f"http://127.0.0.1:{self.port}"
        self._extra_env = dict(extra_env or {})
        self.proc: subprocess.Popen[str] | None = None

    def start(self) -> None:
        env = os.environ.copy()
        for key in (
            "CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC",
            "PEERS_BOT_OUTBOX_TTL_HOURS",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT",
            "PEERS_POLL_DEFAULT_LIMIT",
        ):
            env.pop(key, None)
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
            "PEERS_BOT_OUTBOX_SWEEP_MS": "0",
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

    def sse_capture(self) -> SseEventCapture:
        cap = SseEventCapture(self.port, self.hub_token)
        cap.start()
        return cap

    def req(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = "hub",
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {}
        bearer = self.hub_token if token == "hub" else token
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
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

    def register_peer(
        self,
        name: str,
        *,
        role: str | None = None,
        issue_peer_token: bool = False,
        backend_status: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "logical_name": name,
            "pid": 0,
            "cwd": "/tmp",
            "bridge_mode": "cloud",
        }
        if role:
            payload["role"] = role
        if issue_peer_token:
            payload["issue_peer_token"] = True
        if backend_status:
            payload["backend_status"] = backend_status
            if backend_status == "degraded":
                payload["backend_error"] = "rate_limit"
        status, res = self.req("POST", "/register", payload)
        if status not in (200, 201):
            raise AssertionError(f"register {name} failed: {status} {res}")
        return res

    def create_human(self, name: str = "CEO") -> str:
        status, res = self.req("POST", "/api/peers", {"alias": name, "role": "human"})
        if status not in (200, 201):
            raise AssertionError(f"create human failed: {status} {res}")
        return str(res["id"])

    def sql_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn


class OrphanDismissTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h = OutboxBrokerHarness()
        self.h.start()

    def tearDown(self) -> None:
        self.h.close()

    def test_orphan_dismiss_guards_selective_and_all_preserve_history_and_emit_zero_delivered_sse(self) -> None:
        human_id = self.h.create_human("CEO")
        bot = self.h.register_peer("ActiveBot", issue_peer_token=True)
        bot_id = bot["id"]
        bot_token = bot["peer_token"]

        now = datetime.now(timezone.utc)
        with self.h.sql_conn() as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            cur = conn.cursor()
            orphan_ids: list[int] = []
            for idx, target in enumerate(["dashboard", "hubbot", "deleted-ghost-bot-1", "deleted-ghost-bot-2"]):
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (bot_id, target, f"orphan msg {idx}", _iso(now - timedelta(hours=idx + 1)), f"direct:{target}"),
                )
                orphan_ids.append(int(cur.lastrowid))
            cur.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                (human_id, bot_id, "active bot pending", _iso(now), f"direct:{bot_id}"),
            )
            active_bot_msg_id = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                (bot_id, human_id, "human unread msg", _iso(now), f"direct:{bot_id}"),
            )
            human_msg_id = int(cur.lastrowid)
            conn.commit()

        sse = self.h.sse_capture()
        try:
            # 1) Unauthenticated rejected (401), bot per-peer token rejected (403)
            st, _ = self.h.req("POST", "/api/queues/orphans/dismiss", {"confirm": True}, token=None)
            self.assertEqual(st, 401)
            st, _ = self.h.req("POST", "/api/queues/orphans/dismiss", {"confirm": True}, token=bot_token)
            self.assertEqual(st, 403)

            # 2) Missing or false confirm rejected (400)
            st, _ = self.h.req("POST", "/api/queues/orphans/dismiss", {})
            self.assertEqual(st, 400)
            st, _ = self.h.req("POST", "/api/queues/orphans/dismiss", {"confirm": False})
            self.assertEqual(st, 400)

            # 3) Selective ids: include 2 orphans + active bot msg + human msg
            #    ONLY the 2 orphan IDs may be settled; active bot & human MUST stay delivered=0!
            st, sel_res = self.h.req(
                "POST",
                "/api/queues/orphans/dismiss",
                {"confirm": True, "ids": [orphan_ids[0], orphan_ids[1], active_bot_msg_id, human_msg_id]},
            )
            self.assertEqual(st, 200, sel_res)
            self.assertTrue(sel_res["ok"])
            self.assertEqual(sel_res["dismissed"], 2)
            self.assertEqual(sorted(sel_res["ids"]), sorted(orphan_ids[:2]))
            self.assertEqual(sel_res["remaining_orphans"], 2)

            with self.h.sql_conn() as conn:
                rows = {
                    int(r["id"]): (int(r["delivered"]), r["delivery_state"], r["text"])
                    for r in conn.execute("SELECT id, delivered, delivery_state, text FROM messages").fetchall()
                }
            for oid in orphan_ids[:2]:
                self.assertEqual(rows[oid][0], 0)
                self.assertEqual(rows[oid][1], "dismissed")
                self.assertTrue(rows[oid][2].startswith("orphan msg"))
            for oid in orphan_ids[2:]:
                self.assertEqual(rows[oid][0], 0)
                self.assertEqual(rows[oid][1] or "", "")
            self.assertEqual(rows[active_bot_msg_id][0], 0)
            self.assertEqual(rows[human_msg_id][0], 0)

            # 4) Dismiss all remaining orphans
            st, all_res = self.h.req("POST", "/api/queues/orphans/dismiss", {"confirm": True})
            self.assertEqual(st, 200, all_res)
            self.assertEqual(all_res["dismissed"], 2)
            self.assertEqual(sorted(all_res["ids"]), sorted(orphan_ids[2:]))
            self.assertEqual(all_res["remaining_orphans"], 0)

            # 5) Idempotent re-call returns 0
            st, zero_res = self.h.req("POST", "/api/queues/orphans/dismiss", {"confirm": True})
            self.assertEqual(st, 200)
            self.assertEqual(zero_res["dismissed"], 0)
            self.assertEqual(zero_res["ids"], [])

            # Explicit dismiss MUST NOT emit broadcastMessagesDelivered (message_delivered SSE)
            time.sleep(0.25)
            self.assertEqual(sse.delivered_events(), [])
        finally:
            sse.stop()

        with self.h.sql_conn() as conn:
            total_msgs = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            self.assertEqual(total_msgs, 6)
            audit_rows = conn.execute(
                "SELECT kind, payload_json FROM activity_events WHERE kind = 'queue_orphan_dismiss' ORDER BY seq ASC",
            ).fetchall()
            self.assertEqual(len(audit_rows), 2)
            self.assertEqual(json.loads(audit_rows[0]["payload_json"])["dismissed"], 2)
            self.assertEqual(json.loads(audit_rows[1]["payload_json"])["dismissed"], 2)

        st, bot_q = self.h.req("GET", "/api/queues/bot-delivery")
        self.assertEqual(st, 200)
        self.assertEqual(bot_q["orphan_total"], 0)
        self.assertEqual(bot_q["total"], 1)


class BotOutboxZeroLossQuarantineTests(unittest.TestCase):
    def test_a_default_off_never_auto_quarantines_even_over_25h_or_50_messages(self) -> None:
        """Test A (Default Off): TTL=0 & MAX=0 by default -> zero automatic quarantine."""
        h = OutboxBrokerHarness()  # NO TTL or MAX env vars set!
        h.start()
        try:
            human_id = h.create_human("CEO")
            sender_bot = h.register_peer("PingSender")["id"]
            offline_bot = h.register_peer("OfflineDefaultBot")["id"]
            now = datetime.now(timezone.utc)

            with h.sql_conn() as conn:
                conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (offline_bot,))
                cur = conn.cursor()
                expected_ids: list[int] = []
                # Seed 55 messages including >25h-old ephemeral pings AND CEO messages
                for i in range(55):
                    from_id = sender_bot if i % 2 == 0 else human_id
                    text = f"[ping] status check #{i}" if i % 2 == 0 else f"CEO directive #{i}"
                    sent_at = _iso(now - timedelta(hours=30) + timedelta(seconds=i))
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (from_id, offline_bot, text, sent_at, f"direct:{offline_bot}"),
                    )
                    expected_ids.append(int(cur.lastrowid))
                conn.commit()

            # Poll all 55 across bounded batches -> ZERO quarantined, all 55 delivered!
            received: list[int] = []
            while True:
                st, poll = h.req("POST", "/poll-messages", {"id": offline_bot})
                self.assertEqual(st, 200, poll)
                self.assertNotIn("outbox_sweep", poll)
                received.extend(int(m["id"]) for m in poll["messages"])
                if not poll.get("has_more"):
                    break
            self.assertEqual(received, expected_ids)

            st, bot_q = h.req("GET", "/api/queues/bot-delivery")
            self.assertEqual(st, 200)
            self.assertEqual(bot_q["quarantined_total"], 0)
            self.assertEqual(bot_q["quarantined"], [])
        finally:
            h.close()

    def test_b_25h_ceo_directive_preserved_while_25h_ephemeral_ping_quarantined_without_ack(self) -> None:
        """Test B: With TTL=24h, 25h CEO directive is delivered on reconnect; 25h bot ping is
        quarantined (`delivered=0, delivery_state='quarantined_expired'`, ZERO `message_delivered` SSE)."""
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "24",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "0",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            sender_bot = h.register_peer("HealthBot")["id"]
            target_bot = h.register_peer("ReconnectTargetBot")["id"]
            now = datetime.now(timezone.utc)
            ts_25h_ago = _iso(now - timedelta(hours=25))

            with h.sql_conn() as conn:
                conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (target_bot,))
                cur = conn.cursor()
                # 1) 25h-old CEO directive -> MUST be preserved & delivered
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (human_id, target_bot, "25h CEO instruction: prepare board report", ts_25h_ago, f"direct:{target_bot}"),
                )
                ceo_msg_id = int(cur.lastrowid)

                # 2) 25h-old regular non-ephemeral bot message -> MUST be preserved (fail-closed!)
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (sender_bot, target_bot, "Regular bot work handoff: review PR #527", ts_25h_ago, f"direct:{target_bot}"),
                )
                regular_bot_msg_id = int(cur.lastrowid)

                # 3) 25h-old approval marker message from bot -> MUST be preserved
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (sender_bot, target_bot, "[승인 완료] approval_id=777 deploy approved", ts_25h_ago, f"direct:{target_bot}"),
                )
                approval_msg_id = int(cur.lastrowid)

                # 4) 25h-old task-room ping -> MUST be preserved (task: room guard!)
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (sender_bot, target_bot, "[ping] task room heartbeat", ts_25h_ago, "task:527"),
                )
                task_ping_id = int(cur.lastrowid)

                # 5) 25h-old threaded reply ping -> MUST be preserved (reply_to_id guard!)
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id, reply_to_id) VALUES (?, ?, ?, ?, 0, ?, ?)",
                    (sender_bot, target_bot, "[ping] threaded reply", ts_25h_ago, f"direct:{target_bot}", ceo_msg_id),
                )
                reply_ping_id = int(cur.lastrowid)

                # 6) 25h-old server-marked machine ephemeral keepalive -> eligible for recoverable quarantine_expired
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                    (sender_bot, target_bot, "server keepalive notice #1", ts_25h_ago, f"direct:{target_bot}"),
                )
                old_ping_id = int(cur.lastrowid)

                # 7) Fresh server-marked machine ephemeral notice (10m ago) -> NOT expired, delivered normally
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                    (sender_bot, target_bot, "fresh server keepalive", _iso(now - timedelta(minutes=10)), f"direct:{target_bot}"),
                )
                fresh_ping_id = int(cur.lastrowid)

                # 8) Very old human unread message -> NEVER touched even if marked ephemeral_pending
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                    (sender_bot, human_id, "old human notice", _iso(now - timedelta(days=5)), f"direct:{sender_bot}"),
                )
                old_human_id = int(cur.lastrowid)
                conn.commit()

            sse = h.sse_capture()
            try:
                # Peek poll first (`mark_delivered: false`): triggers quarantine sweep WITHOUT delivering anything!
                st, peek = h.req("POST", "/poll-messages", {"id": target_bot, "mark_delivered": False})
                self.assertEqual(st, 200, peek)
                self.assertEqual(
                    peek.get("outbox_sweep"),
                    {"quarantined_expired_count": 1, "quarantined_overflow_count": 0},
                )
                expected_active = [
                    ceo_msg_id,
                    regular_bot_msg_id,
                    approval_msg_id,
                    task_ping_id,
                    reply_ping_id,
                    fresh_ping_id,
                ]
                self.assertEqual([int(m["id"]) for m in peek["messages"]], expected_active)

                # Quarantining MUST emit ZERO message_delivered SSE events!
                time.sleep(0.25)
                self.assertEqual(sse.delivered_events(), [])

                # Verify DB state: quarantined ping STILL has delivered=0!
                with h.sql_conn() as conn:
                    rows = {
                        int(r["id"]): (int(r["delivered"]), r["delivery_state"], r["text"])
                        for r in conn.execute("SELECT id, delivered, delivery_state, text FROM messages").fetchall()
                    }
                self.assertEqual(rows[old_ping_id][0], 0)
                self.assertEqual(rows[old_ping_id][1], "quarantined_expired")
                self.assertEqual(rows[old_ping_id][2], "server keepalive notice #1")
                for keep_id in expected_active:
                    self.assertEqual(rows[keep_id][0], 0)
                    self.assertNotIn(rows[keep_id][1] or "", ("quarantined_expired", "quarantined_overflow", "dismissed"))
                self.assertEqual(rows[old_human_id][0], 0)

                # Activity event logged as `bot_outbox_quarantined`
                with h.sql_conn() as conn:
                    ev = conn.execute(
                        "SELECT payload_json FROM activity_events WHERE kind = 'bot_outbox_quarantined' ORDER BY seq DESC LIMIT 1",
                    ).fetchone()
                    self.assertIsNotNone(ev)
                    payload = json.loads(ev["payload_json"])
                    self.assertEqual(payload["quarantined_expired_count"], 1)
                    self.assertTrue(payload["recoverable"])

                # Now bot actually polls with mark_delivered=True -> CEO directive + all protected delivered!
                st, live_poll = h.req("POST", "/poll-messages", {"id": target_bot, "mark_delivered": True})
                self.assertEqual(st, 200, live_poll)
                self.assertEqual([int(m["id"]) for m in live_poll["messages"]], expected_active)
                delivered_sse_ids = sse.wait_for_delivered_ids(set(expected_active))
                self.assertTrue(set(expected_active).issubset(set(delivered_sse_ids)))
                self.assertNotIn(old_ping_id, delivered_sse_ids)
            finally:
                sse.stop()
        finally:
            h.close()

    def test_c_51st_important_message_preserved_while_excess_ephemeral_pings_quarantined(self) -> None:
        """Test C: With MAX=50, 51 important messages (CEO/approval/reply/task) to an offline bot
        are ALL preserved & delivered on reconnect; excess ephemeral bot pings move to recoverable
        `quarantined_overflow` (`delivered=0`, ZERO `message_delivered` SSE)."""
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "0",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "50",
            "PEERS_POLL_DEFAULT_LIMIT": "100",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            sender_bot = h.register_peer("MonitorBot")["id"]
            off_bot = h.register_peer("OfflineCapBot")["id"]
            deg_bot = h.register_peer("DegradedCapBot", backend_status="degraded")["id"]
            ok_bot = h.register_peer("HealthyOnlineBot", backend_status="ok")["id"]
            now = datetime.now(timezone.utc)

            with h.sql_conn() as conn:
                conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (off_bot,))
                cur = conn.cursor()

                # Seed 51 important messages + 4 ephemeral pings to offline_bot (total 55 > MAX 50)
                important_ids: list[int] = []
                # First create a seed message ID to reference for reply_to_id
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (human_id, off_bot, "CEO instruction #0", _iso(now - timedelta(minutes=60)), f"direct:{off_bot}"),
                )
                seed_id = int(cur.lastrowid)
                important_ids.append(seed_id)

                for i in range(1, 51):
                    ts = _iso(now - timedelta(minutes=60) + timedelta(seconds=i))
                    mod = i % 4
                    if mod == 0:
                        # CEO directive
                        cur.execute(
                            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                            (human_id, off_bot, f"CEO directive #{i}", ts, f"direct:{off_bot}"),
                        )
                    elif mod == 1:
                        # Approval / decision marker
                        cur.execute(
                            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                            (sender_bot, off_bot, f"[확정] approval_id={i} budget confirmed", ts, f"direct:{off_bot}"),
                        )
                    elif mod == 2:
                        # Threaded reply
                        cur.execute(
                            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id, reply_to_id) VALUES (?, ?, ?, ?, 0, ?, ?)",
                            (sender_bot, off_bot, f"[ping] threaded reply #{i}", ts, f"direct:{off_bot}", seed_id),
                        )
                    else:
                        # Task room directive
                        cur.execute(
                            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                            (sender_bot, off_bot, f"Task update #{i}", ts, f"task:{i}"),
                        )
                    important_ids.append(int(cur.lastrowid))

                # Add 4 server-marked ephemeral notices to off_bot -> overflow = 55 - 50 = 5,
                # ONLY the 4 eligible server-marked ephemeral notices may be quarantined; ALL 51 important preserved!
                off_ping_ids: list[int] = []
                for j in range(4):
                    ts = _iso(now - timedelta(minutes=5) + timedelta(seconds=j))
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                        (sender_bot, off_bot, f"server keepalive #{j}", ts, f"direct:{off_bot}"),
                    )
                    off_ping_ids.append(int(cur.lastrowid))

                # Also seed 53 server-marked ephemeral notices to degraded online bot (should quarantine oldest 3, keep newest 50)
                deg_ping_ids: list[int] = []
                for j in range(53):
                    ts = _iso(now - timedelta(minutes=30) + timedelta(seconds=j))
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                        (sender_bot, deg_bot, f"server degraded tick #{j}", ts, f"direct:{deg_bot}"),
                    )
                    deg_ping_ids.append(int(cur.lastrowid))

                # And 53 server-marked ephemeral notices to healthy online bot (MUST NOT be quarantined!)
                ok_ping_ids: list[int] = []
                for j in range(53):
                    ts = _iso(now - timedelta(minutes=30) + timedelta(seconds=j))
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                        (sender_bot, ok_bot, f"server healthy tick #{j}", ts, f"direct:{ok_bot}"),
                    )
                    ok_ping_ids.append(int(cur.lastrowid))
                conn.commit()

            sse = h.sse_capture()
            try:
                # 1) Offline bot reconnect peek -> all 51 important preserved, only 4 pings quarantined
                st, off_poll = h.req("POST", "/poll-messages", {"id": off_bot, "mark_delivered": False})
                self.assertEqual(st, 200, off_poll)
                self.assertEqual(
                    off_poll.get("outbox_sweep"),
                    {"quarantined_expired_count": 0, "quarantined_overflow_count": 4},
                )
                self.assertEqual([int(m["id"]) for m in off_poll["messages"]], important_ids)
                self.assertEqual(len(off_poll["messages"]), 51)

                # 2) Degraded online bot peek -> oldest 3 pings quarantined, newest 50 active
                st, deg_poll = h.req("POST", "/poll-messages", {"id": deg_bot, "mark_delivered": False})
                self.assertEqual(st, 200, deg_poll)
                self.assertEqual(
                    deg_poll.get("outbox_sweep"),
                    {"quarantined_expired_count": 0, "quarantined_overflow_count": 3},
                )
                self.assertEqual([int(m["id"]) for m in deg_poll["messages"]], deg_ping_ids[-50:])

                # 3) Healthy online bot -> ZERO quarantined, all 53 active!
                st, ok_poll = h.req("POST", "/poll-messages", {"id": ok_bot, "mark_delivered": False})
                self.assertEqual(st, 200, ok_poll)
                self.assertNotIn("outbox_sweep", ok_poll)
                self.assertEqual([int(m["id"]) for m in ok_poll["messages"]], ok_ping_ids)

                # ZERO message_delivered SSE events emitted by any quarantine!
                time.sleep(0.25)
                self.assertEqual(sse.delivered_events(), [])
            finally:
                sse.stop()

            # Verify DB: all 7 quarantined pings keep delivered=0 & delivery_state='quarantined_overflow'
            with h.sql_conn() as conn:
                q_rows = conn.execute(
                    "SELECT id, delivered, delivery_state FROM messages WHERE delivery_state = 'quarantined_overflow' ORDER BY id ASC",
                ).fetchall()
                self.assertEqual([int(r["id"]) for r in q_rows], sorted(off_ping_ids + deg_ping_ids[:3]))
                for r in q_rows:
                    self.assertEqual(int(r["delivered"]), 0)
        finally:
            h.close()

    def test_d_recoverable_quarantine_visibility_restore_delivery_and_explicit_dismiss(self) -> None:
        """Test D: Quarantined items expose exact original text in GET /api/queues/bot-delivery,
        can be restored via /quarantine/restore and actually delivered to the bot, OR explicitly
        cancelled via /quarantine/dismiss with ZERO message_delivered SSE."""
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "24",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "0",
        })
        h.start()
        try:
            sender_bot = h.register_peer("PingBot", issue_peer_token=True)
            sender_id = sender_bot["id"]
            sender_token = sender_bot["peer_token"]
            target_bot = h.register_peer("RecoverBot")["id"]
            now = datetime.now(timezone.utc)
            ts_old = _iso(now - timedelta(hours=30))
            restore_text = "[ping] exact original text for restore check #101"
            dismiss_text = "[keepalive] exact original text for explicit cancel #102"

            with h.sql_conn() as conn:
                conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (target_bot,))
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                    (sender_id, target_bot, restore_text, ts_old, f"direct:{target_bot}"),
                )
                restore_id = int(cur.lastrowid)
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                    (sender_id, target_bot, dismiss_text, ts_old, f"direct:{target_bot}"),
                )
                dismiss_id = int(cur.lastrowid)
                conn.commit()

            # Trigger quarantine via reconnect poll
            st, poll0 = h.req("POST", "/poll-messages", {"id": target_bot, "mark_delivered": False})
            self.assertEqual(st, 200, poll0)
            self.assertEqual(poll0["messages"], [])
            self.assertEqual(
                poll0.get("outbox_sweep"),
                {"quarantined_expired_count": 2, "quarantined_overflow_count": 0},
            )

            # 1) GET /api/queues/bot-delivery exposes exact quarantine metadata & full body
            st, q_view = h.req("GET", "/api/queues/bot-delivery")
            self.assertEqual(st, 200, q_view)
            self.assertEqual(q_view["total"], 0)
            self.assertEqual(q_view["quarantined_total"], 2)
            by_id = {int(item["message_id"]): item for item in q_view["quarantined"]}
            self.assertEqual(set(by_id.keys()), {restore_id, dismiss_id})
            self.assertEqual(by_id[restore_id]["body"], restore_text)
            self.assertEqual(by_id[restore_id]["reason"], "expired")
            self.assertEqual(by_id[restore_id]["bot_id"], target_bot)
            self.assertEqual(by_id[restore_id]["room_id"], f"direct:{target_bot}")
            self.assertEqual(by_id[restore_id]["sent_at"], ts_old)
            self.assertEqual(by_id[dismiss_id]["body"], dismiss_text)

            # 2) Auth & confirm guards on restore and dismiss endpoints
            for endpoint in (
                "/api/queues/bot-delivery/quarantine/restore",
                "/api/queues/bot-delivery/quarantine/dismiss",
            ):
                st, _ = h.req("POST", endpoint, {"confirm": True}, token=None)
                self.assertEqual(st, 401)
                st, _ = h.req("POST", endpoint, {"confirm": True}, token=sender_token)
                self.assertEqual(st, 403)
                st, _ = h.req("POST", endpoint, {})
                self.assertEqual(st, 400)
                st, _ = h.req("POST", endpoint, {"confirm": False})
                self.assertEqual(st, 400)

            sse = h.sse_capture()
            try:
                # 3) Explicit operator dismiss of dismiss_id -> delivered=0, delivery_state='dismissed',
                #    ZERO message_delivered SSE!
                st, dis_res = h.req(
                    "POST",
                    "/api/queues/bot-delivery/quarantine/dismiss",
                    {"confirm": True, "ids": [dismiss_id]},
                )
                self.assertEqual(st, 200, dis_res)
                self.assertTrue(dis_res["ok"])
                self.assertEqual(dis_res["dismissed"], 1)
                self.assertEqual(dis_res["ids"], [dismiss_id])
                self.assertEqual(dis_res["remaining_quarantined"], 1)

                with h.sql_conn() as conn:
                    d_row = conn.execute(
                        "SELECT delivered, delivery_state, text FROM messages WHERE id = ?",
                        (dismiss_id,),
                    ).fetchone()
                    self.assertEqual((int(d_row["delivered"]), d_row["delivery_state"], d_row["text"]), (0, "dismissed", dismiss_text))

                # 4) Operator restore of restore_id -> delivered=0, delivery_state='restored_pending'
                st, res_res = h.req(
                    "POST",
                    "/api/queues/bot-delivery/quarantine/restore",
                    {"confirm": True, "ids": [restore_id]},
                )
                self.assertEqual(st, 200, res_res)
                self.assertTrue(res_res["ok"])
                self.assertEqual(res_res["restored"], 1)
                self.assertEqual(res_res["ids"], [restore_id])
                self.assertEqual(res_res["remaining_quarantined"], 0)

                with h.sql_conn() as conn:
                    r_row = conn.execute(
                        "SELECT delivered, delivery_state FROM messages WHERE id = ?",
                        (restore_id,),
                    ).fetchone()
                    self.assertEqual((int(r_row["delivered"]), r_row["delivery_state"]), (0, "restored_pending"))

                # Neither dismiss nor restore emits message_delivered SSE!
                time.sleep(0.25)
                self.assertEqual(sse.delivered_events(), [])

                # Active queue now contains restore_id, quarantine is empty
                st, q_after = h.req("GET", "/api/queues/bot-delivery")
                self.assertEqual(st, 200)
                self.assertEqual(q_after["quarantined_total"], 0)
                self.assertEqual(q_after["total"], 1)
                self.assertEqual([int(it["message_id"]) for it in q_after["items"]], [restore_id])

                # 5) Bot polls with mark_delivered=True -> ACTUALLY receives restore_id (NOT re-quarantined!),
                #    transitions to delivered=1, delivery_state='delivered',
                #    and real bot ACK emits message_delivered SSE ONLY for restore_id (NEVER dismiss_id)!
                st, poll1 = h.req("POST", "/poll-messages", {"id": target_bot, "mark_delivered": True})
                self.assertEqual(st, 200, poll1)
                self.assertEqual([int(m["id"]) for m in poll1["messages"]], [restore_id])
                self.assertEqual(poll1["messages"][0]["text"], restore_text)

                with h.sql_conn() as conn:
                    r_after = conn.execute(
                        "SELECT delivered, delivery_state FROM messages WHERE id = ?",
                        (restore_id,),
                    ).fetchone()
                    self.assertEqual((int(r_after["delivered"]), r_after["delivery_state"]), (1, "delivered"))

                delivered_ids = sse.wait_for_delivered_ids({restore_id})
                self.assertIn(restore_id, delivered_ids)
                self.assertNotIn(dismiss_id, delivered_ids)
            finally:
                sse.stop()
        finally:
            h.close()

    def test_e_legacy_client_bounded_poll_without_cursor_delivers_all_45_in_order(self) -> None:
        """Test E: Seed 45 undelivered messages; legacy client polls repeatedly WITHOUT limit or
        after_id (mark_delivered: true) under default PEERS_POLL_DEFAULT_LIMIT=20 ->
        20 (has_more=true, remaining=25), 20 (has_more=true, remaining=5),
        5 (has_more=false, remaining=0) -> 45/45 delivered in ascending order, 0 lost, 0 duplicates."""
        h = OutboxBrokerHarness()  # default PEERS_POLL_DEFAULT_LIMIT=20, TTL=0, MAX=0
        h.start()
        try:
            human_id = h.create_human("CEO")
            bot_id = h.register_peer("LegacyPollBot")["id"]
            now = datetime.now(timezone.utc)

            with h.sql_conn() as conn:
                cur = conn.cursor()
                seeded_ids: list[int] = []
                for i in range(45):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, bot_id, f"ordered msg {i}", _iso(now - timedelta(seconds=60 - i)), f"direct:{bot_id}"),
                    )
                    seeded_ids.append(int(cur.lastrowid))
                conn.commit()

            # Poll 1: no limit, no after_id, mark_delivered=true
            st, p1 = h.req("POST", "/poll-messages", {"id": bot_id, "mark_delivered": True})
            self.assertEqual(st, 200, p1)
            ids1 = [int(m["id"]) for m in p1["messages"]]
            self.assertEqual(len(ids1), 20)
            self.assertEqual(ids1, seeded_ids[:20])
            self.assertTrue(p1["has_more"])
            self.assertEqual(p1["remaining_count"], 25)
            self.assertEqual(p1["next_after_id"], seeded_ids[19])

            # Poll 2: no limit, no after_id, mark_delivered=true
            st, p2 = h.req("POST", "/poll-messages", {"id": bot_id, "mark_delivered": True})
            self.assertEqual(st, 200, p2)
            ids2 = [int(m["id"]) for m in p2["messages"]]
            self.assertEqual(len(ids2), 20)
            self.assertEqual(ids2, seeded_ids[20:40])
            self.assertTrue(p2["has_more"])
            self.assertEqual(p2["remaining_count"], 5)
            self.assertEqual(p2["next_after_id"], seeded_ids[39])

            # Poll 3: final 5
            st, p3 = h.req("POST", "/poll-messages", {"id": bot_id, "mark_delivered": True})
            self.assertEqual(st, 200, p3)
            ids3 = [int(m["id"]) for m in p3["messages"]]
            self.assertEqual(len(ids3), 5)
            self.assertEqual(ids3, seeded_ids[40:])
            self.assertFalse(p3["has_more"])
            self.assertEqual(p3["remaining_count"], 0)
            self.assertIsNone(p3["next_after_id"])

            # Total: 45/45 exact ascending order, 0 lost, 0 duplicates
            all_delivered = ids1 + ids2 + ids3
            self.assertEqual(all_delivered, seeded_ids)
            self.assertEqual(len(set(all_delivered)), 45)

            # Poll 4: empty
            st, p4 = h.req("POST", "/poll-messages", {"id": bot_id, "mark_delivered": True})
            self.assertEqual(st, 200)
            self.assertEqual(p4["messages"], [])
            self.assertFalse(p4["has_more"])
            self.assertEqual(p4["remaining_count"], 0)
        finally:
            h.close()

    def test_heartbeat_reconnect_quarantines_only_ephemeral_and_poll_limit_zero_opt_out(self) -> None:
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "12",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "5",
            "PEERS_POLL_DEFAULT_LIMIT": "0",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            sender_bot = h.register_peer("HbSender")["id"]
            bot_hb = h.register_peer("ReconnectHbBot")["id"]
            now = datetime.now(timezone.utc)

            with h.sql_conn() as conn:
                conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (bot_hb,))
                cur = conn.cursor()
                # 2 expired server-marked ephemeral notices + 1 expired CEO directive + 8 fresh server-marked ephemeral notices
                for i in range(2):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                        (sender_bot, bot_hb, f"server old hb notice #{i}", _iso(now - timedelta(hours=18 - i)), f"direct:{bot_hb}"),
                    )
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (human_id, bot_hb, "old CEO directive for hb bot", _iso(now - timedelta(hours=20)), f"direct:{bot_hb}"),
                )
                ceo_id = int(cur.lastrowid)
                fresh_ping_ids: list[int] = []
                for i in range(8):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                        (sender_bot, bot_hb, f"server fresh notice #{i}", _iso(now - timedelta(minutes=20 - i)), f"direct:{bot_hb}"),
                    )
                    fresh_ping_ids.append(int(cur.lastrowid))
                conn.commit()

            # Heartbeat reconnect runs sweep BEFORE flipping online:
            # 2 old pings -> quarantined_expired; remaining = 1 CEO + 8 fresh pings = 9 > MAX 5 -> oldest 4 fresh pings -> quarantined_overflow;
            # Active = 1 CEO + newest 4 fresh pings = 5!
            st, hb = h.req("POST", "/heartbeat", {"id": bot_hb, "bridge_mode": "cloud"})
            self.assertEqual(st, 200, hb)
            self.assertTrue(hb["ok"])

            st, poll = h.req("POST", "/poll-messages", {"id": bot_hb})
            self.assertEqual(st, 200, poll)
            self.assertEqual([int(m["id"]) for m in poll["messages"]], [ceo_id] + fresh_ping_ids[-4:])

            # Zero rows deleted, all quarantined rows keep delivered=0
            with h.sql_conn() as conn:
                q_exp = int(conn.execute("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND delivery_state = 'quarantined_expired'").fetchone()[0])
                q_ovf = int(conn.execute("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND delivery_state = 'quarantined_overflow'").fetchone()[0])
                self.assertEqual(q_exp, 2)
                self.assertEqual(q_ovf, 4)
        finally:
            h.close()


class LegacySchemaUpgradeMigrationTests(unittest.TestCase):
    def test_preexisting_db_without_delivery_state_column_upgrades_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            now = datetime.now(timezone.utc)
            with sqlite3.connect(db_path) as conn:
                conn.executescript(
                    """
                    CREATE TABLE peers (
                      id TEXT PRIMARY KEY,
                      pid INTEGER NOT NULL,
                      cwd TEXT NOT NULL,
                      git_root TEXT,
                      tty TEXT,
                      summary TEXT NOT NULL DEFAULT '',
                      registered_at TEXT NOT NULL,
                      last_seen TEXT NOT NULL
                    );
                    CREATE TABLE messages (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      from_id TEXT NOT NULL,
                      to_id TEXT NOT NULL,
                      text TEXT NOT NULL,
                      sent_at TEXT NOT NULL,
                      delivered INTEGER NOT NULL DEFAULT 0
                    );
                    """,
                )
                conn.execute(
                    "INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen) VALUES (?, 0, '/tmp', '', ?, ?)",
                    ("legacy-bot", _iso(now - timedelta(days=3)), _iso(now)),
                )
                conn.execute(
                    "INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen) VALUES (?, 0, '/tmp', '', ?, ?)",
                    ("legacy-pinger", _iso(now - timedelta(days=3)), _iso(now)),
                )
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES ('dashboard', 'legacy-bot', 'old delivered', ?, 1)",
                    (_iso(now - timedelta(days=3)),),
                )
                # Stale dashboard/CEO message -> MUST stay active even with TTL=24
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES ('dashboard', 'legacy-bot', 'stale dashboard directive', ?, 0)",
                    (_iso(now - timedelta(days=2)),),
                )
                # Stale unclassified plain-text bot message (even with `[ping]` prefix) -> MUST stay active!
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES ('legacy-pinger', 'legacy-bot', '[ping] stale bot healthcheck', ?, 0)",
                    (_iso(now - timedelta(days=2)),),
                )
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES ('legacy-bot', 'dashboard', 'legacy orphan', ?, 0)",
                    (_iso(now - timedelta(days=2)),),
                )
                conn.commit()

            h = OutboxBrokerHarness(db_path=db_path, extra_env={"PEERS_BOT_OUTBOX_TTL_HOURS": "24"})
            h.start()
            try:
                with h.sql_conn() as conn:
                    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
                    self.assertIn("delivery_state", cols)
                    rows = {
                        r["text"]: (int(r["delivered"]), r["delivery_state"])
                        for r in conn.execute("SELECT text, delivered, delivery_state FROM messages").fetchall()
                    }
                self.assertEqual(rows["old delivered"][0], 1)
                self.assertEqual(rows["stale dashboard directive"], (0, ""))
                # Plain-text `[ping]` without trusted server ephemeral marker MUST stay protected!
                self.assertEqual(rows["[ping] stale bot healthcheck"], (0, ""))
                self.assertEqual(rows["legacy orphan"][0], 0)

                st, res = h.req("POST", "/api/queues/orphans/dismiss", {"confirm": True})
                self.assertEqual(st, 200, res)
                self.assertEqual(res["dismissed"], 1)
                with h.sql_conn() as conn:
                    st_row = conn.execute(
                        "SELECT delivered, delivery_state FROM messages WHERE text = 'legacy orphan'",
                    ).fetchone()
                    # Terminal cancel keeps delivered=0, distinct from real bot ACK!
                    self.assertEqual((int(st_row[0]), st_row[1]), (0, "dismissed"))
            finally:
                h.close()


class DurableRestoredAndTrustedEphemeralAndDismissSeparationTests(unittest.TestCase):
    def test_restored_pending_survives_over_200_activity_events_and_broker_restart(self) -> None:
        """Durable row-level `restored_pending`: restoring a quarantined ephemeral message
        persists `delivery_state='restored_pending'` on the row itself, survives >220
        activity events (and clearing `activity_events`) + full broker restart + subsequent
        TTL/cap sweeps, and delivers cleanly on bot reconnect."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "durable_restore.db"
            env = {
                "PEERS_BOT_OUTBOX_TTL_HOURS": "24",
                "PEERS_BOT_OUTBOX_MAX_PER_BOT": "1",
            }
            h1 = OutboxBrokerHarness(db_path=db_path, extra_env=env)
            h1.start()
            try:
                sender_bot = h1.register_peer("SystemKeepaliveSender")["id"]
                target_bot = h1.register_peer("DurableRestoreBot")["id"]
                now = datetime.now(timezone.utc)
                ts_48h_ago = _iso(now - timedelta(hours=48))
                body_text = "server keepalive notice restored by operator"

                with h1.sql_conn() as conn:
                    conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (target_bot,))
                    cur = conn.cursor()
                    # Seed a server-marked ephemeral notice (both column marker and server trace flag)
                    cur.execute(
                        """INSERT INTO messages
                           (from_id, to_id, text, sent_at, delivered, delivery_state, room_id, trace_json)
                           VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?, ?)""",
                        (
                            sender_bot,
                            target_bot,
                            body_text,
                            ts_48h_ago,
                            f"direct:{target_bot}",
                            json.dumps({"ephemeral_notice": True}),
                        ),
                    )
                    restored_msg_id = int(cur.lastrowid)
                    # Add a second normal message so total > MAX=1 as well
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (sender_bot, target_bot, "normal bot work item", _iso(now - timedelta(minutes=5)), f"direct:{target_bot}"),
                    )
                    normal_msg_id = int(cur.lastrowid)
                    conn.commit()

                # Trigger quarantine via peek poll
                st, peek0 = h1.req("POST", "/poll-messages", {"id": target_bot, "mark_delivered": False})
                self.assertEqual(st, 200, peek0)
                self.assertEqual(
                    peek0.get("outbox_sweep"),
                    {"quarantined_expired_count": 1, "quarantined_overflow_count": 0},
                )
                self.assertEqual([int(m["id"]) for m in peek0["messages"]], [normal_msg_id])

                # Restore quarantined message -> persists delivery_state='restored_pending' (delivered=0)
                st, restore_res = h1.req(
                    "POST",
                    "/api/queues/bot-delivery/quarantine/restore",
                    {"confirm": True, "ids": [restored_msg_id]},
                )
                self.assertEqual(st, 200, restore_res)
                self.assertEqual(restore_res["restored"], 1)

                with h1.sql_conn() as conn:
                    row = conn.execute(
                        "SELECT delivered, delivery_state FROM messages WHERE id = ?",
                        (restored_msg_id,),
                    ).fetchone()
                    self.assertEqual((int(row["delivered"]), row["delivery_state"]), (0, "restored_pending"))

                    # Flood >220 activity_events rows AND delete the restore activity event
                    # to prove durability does NOT depend on activity_events history!
                    conn.execute("DELETE FROM activity_events WHERE kind = 'bot_outbox_quarantine_restore'")
                    for idx in range(230):
                        conn.execute(
                            """INSERT INTO activity_events
                               (kind, object_key, room_id, actor_id, summary, payload_json, created_at)
                               VALUES ('synthetic_noise', ?, NULL, 'system', ?, '{}', ?)""",
                            (f"noise:{idx}", f"noise #{idx}", _iso(now)),
                        )
                    # Force bot offline again so startup + reconnect sweeps run under TTL=24h & MAX=1
                    conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (target_bot,))
                    conn.commit()
            finally:
                h1.stop()

            # Restart broker on the same DB -> startup sweep runs immediately!
            h2 = OutboxBrokerHarness(db_path=db_path, extra_env=env)
            h2.start()
            try:
                with h2.sql_conn() as conn:
                    row = conn.execute(
                        "SELECT delivered, delivery_state FROM messages WHERE id = ?",
                        (restored_msg_id,),
                    ).fetchone()
                    self.assertEqual(
                        (int(row["delivered"]), row["delivery_state"]),
                        (0, "restored_pending"),
                        "startup sweep must NEVER re-quarantine restored_pending after >220 events + restart",
                    )

                # Heartbeat reconnect sweep + poll -> MUST NOT re-quarantine and MUST deliver!
                st, hb = h2.req("POST", "/heartbeat", {"id": target_bot, "bridge_mode": "cloud"})
                self.assertEqual(st, 200, hb)
                st, poll = h2.req("POST", "/poll-messages", {"id": target_bot, "mark_delivered": True})
                self.assertEqual(st, 200, poll)
                self.assertNotIn("outbox_sweep", poll)
                polled_ids = [int(m["id"]) for m in poll["messages"]]
                self.assertIn(restored_msg_id, polled_ids)
                self.assertIn(normal_msg_id, polled_ids)

                # Real bot ACK sets delivered=1, delivery_state='delivered' (clears restored_pending)
                with h2.sql_conn() as conn:
                    row_after = conn.execute(
                        "SELECT delivered, delivery_state FROM messages WHERE id = ?",
                        (restored_msg_id,),
                    ).fetchone()
                    self.assertEqual((int(row_after["delivered"]), row_after["delivery_state"]), (1, "delivered"))
            finally:
                h2.close()

    def test_untrusted_heartbeat_prefix_and_client_trace_never_auto_quarantined(self) -> None:
        """Natural-language prefixes like `[heartbeat] urgent production alert`, client-supplied
        trace JSON flags, AND legacy pre-#527 rows with `delivery_state=''` + any `trace_json`
        (even `{"ephemeral_notice": true, "silent_routine_verified": true}`) MUST NEVER be
        auto-quarantined under TTL=24h + MAX=1. ONLY the server-only `delivery_state='ephemeral_pending'`
        column marker qualifies."""
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "24",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "1",
        })
        h.start()
        try:
            sender = h.register_peer("UntrustedSenderBot", issue_peer_token=True)
            sender_id = sender["id"]
            sender_token = sender["peer_token"]
            target_id = h.register_peer("ProtectedTargetBot")["id"]
            now = datetime.now(timezone.utc)
            ts_48h_ago = _iso(now - timedelta(hours=48))

            # 1) Send `[heartbeat] urgent production alert` via real HTTP /send-message
            st, s1 = h.req(
                "POST",
                "/send-message",
                {
                    "from_id": sender_id,
                    "to_id": target_id,
                    "text": "[heartbeat] urgent production alert",
                },
                token=sender_token,
            )
            self.assertIn(st, (200, 201), s1)
            self.assertTrue(s1.get("ok"), s1)

            # 2) Send message attempting to spoof client trace flags via HTTP /send-message
            st, s2 = h.req(
                "POST",
                "/send-message",
                {
                    "from_id": sender_id,
                    "to_id": target_id,
                    "text": "[ping] spoofed trace operational notice",
                    "trace": {
                        "ephemeral": True,
                        "non_critical": True,
                        "kind": "heartbeat",
                        "message_kind": "ping",
                        "ephemeral_notice": True,
                        "silent_routine_verified": True,
                        "provider": "spoof-test",
                    },
                },
                token=sender_token,
            )
            self.assertIn(st, (200, 201), s2)
            self.assertTrue(s2.get("ok"), s2)

            # Verify sanitizeTracePayload stripped all server-only & untrusted ephemeral fields!
            with h.sql_conn() as conn:
                heartbeat_nl_id = int(
                    conn.execute(
                        "SELECT id FROM messages WHERE text = '[heartbeat] urgent production alert' ORDER BY id DESC LIMIT 1",
                    ).fetchone()["id"],
                )
                spoofed_http_id = int(
                    conn.execute(
                        "SELECT id FROM messages WHERE text = '[ping] spoofed trace operational notice' ORDER BY id DESC LIMIT 1",
                    ).fetchone()["id"],
                )
                trace_row = conn.execute(
                    "SELECT delivery_state, trace_json FROM messages WHERE id = ?",
                    (spoofed_http_id,),
                ).fetchone()
                self.assertEqual(trace_row["delivery_state"] or "", "")
                persisted_trace = json.loads(trace_row["trace_json"]) if trace_row["trace_json"] else {}
                for forbidden_key in ("ephemeral", "non_critical", "kind", "message_kind", "ephemeral_notice", "silent_routine_verified"):
                    self.assertNotIn(forbidden_key, persisted_trace)

                # Age both untrusted messages to 48h ago and mark target offline
                conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (target_id,))
                conn.execute("UPDATE messages SET sent_at = ? WHERE id IN (?, ?)", (ts_48h_ago, heartbeat_nl_id, spoofed_http_id))

                cur = conn.cursor()
                # 3) Raw DB row carrying untrusted trace flags (`ephemeral`/`kind`/`non_critical`)
                #    with `delivery_state=''` MUST stay protected!
                cur.execute(
                    """INSERT INTO messages
                       (from_id, to_id, text, sent_at, delivered, delivery_state, room_id, trace_json)
                       VALUES (?, ?, ?, ?, 0, '', ?, ?)""",
                    (
                        sender_id,
                        target_id,
                        "[keepalive] raw untrusted trace flag message",
                        ts_48h_ago,
                        f"direct:{target_id}",
                        json.dumps({"ephemeral": True, "non_critical": True, "kind": "heartbeat", "message_kind": "keepalive"}),
                    ),
                )
                raw_untrusted_trace_id = int(cur.lastrowid)

                # 4) Legacy pre-#527 row with `delivery_state=''` AND `trace_json` carrying BOTH
                #    `ephemeral_notice: true` and `silent_routine_verified: true` MUST NEVER be
                #    auto-quarantined — `delivery_state='ephemeral_pending'` is the SOLE trust criterion!
                cur.execute(
                    """INSERT INTO messages
                       (from_id, to_id, text, sent_at, delivered, delivery_state, room_id, trace_json)
                       VALUES (?, ?, ?, ?, 0, '', ?, ?)""",
                    (
                        sender_id,
                        target_id,
                        "legacy pre-527 row with trace_json flags only",
                        ts_48h_ago,
                        f"direct:{target_id}",
                        json.dumps({"ephemeral_notice": True, "silent_routine_verified": True}),
                    ),
                )
                legacy_trace_only_id = int(cur.lastrowid)

                # 5) Explicit server-only column marker (`delivery_state='ephemeral_pending'`) -> SOLE valid candidate
                cur.execute(
                    """INSERT INTO messages
                       (from_id, to_id, text, sent_at, delivered, delivery_state, room_id)
                       VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)""",
                    (sender_id, target_id, "server machine keepalive #1", ts_48h_ago, f"direct:{target_id}"),
                )
                server_col_ephemeral_id = int(cur.lastrowid)
                conn.commit()

            # Reconnect poll under TTL=24h + MAX=1:
            # ONLY the single `delivery_state='ephemeral_pending'` row may be quarantined!
            # ALL 4 other rows (including legacy `delivery_state=''` + `trace_json` flags) MUST be delivered!
            st, poll = h.req("POST", "/poll-messages", {"id": target_id, "mark_delivered": True})
            self.assertEqual(st, 200, poll)
            self.assertEqual(
                poll.get("outbox_sweep"),
                {"quarantined_expired_count": 1, "quarantined_overflow_count": 0},
            )
            delivered_ids = [int(m["id"]) for m in poll["messages"]]
            self.assertEqual(
                delivered_ids,
                sorted([heartbeat_nl_id, spoofed_http_id, raw_untrusted_trace_id, legacy_trace_only_id]),
            )

            with h.sql_conn() as conn:
                q_ids = [
                    int(r["id"])
                    for r in conn.execute(
                        "SELECT id FROM messages WHERE delivery_state = 'quarantined_expired' ORDER BY id ASC",
                    ).fetchall()
                ]
                self.assertEqual(q_ids, [server_col_ephemeral_id])
        finally:
            h.close()

    def test_terminal_dismiss_separated_from_real_ack_across_poll_mcp_reregister_and_stats(self) -> None:
        """Terminal explicit cancel (`delivered=0, delivery_state='dismissed'`) is strictly
        distinct from real bot ACK (`delivered=1`):
        - DB rows retain `delivered=0, delivery_state='dismissed'`
        - ZERO `message_delivered` SSE events
        - `/poll-messages`, MCP `check_inbox`, MCP `ack_inbox`, `/api/ack-messages`,
          `/mark-message-delivered`, and a re-registered peer with the orphan's ID NEVER
          receive or ACK dismissed rows
        - `delivery_rate`, `delivery_delivered_24h`, `delivery_rate_pct`, and unanswered
          tracking NEVER miscount dismissed rows as real bot-ACKed deliveries."""
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "24",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "0",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            sender_id = h.register_peer("ProducerBot")["id"]
            target = h.register_peer("AckSepBot", issue_peer_token=True)
            target_id = target["id"]
            target_token = target["peer_token"]
            now = datetime.now(timezone.utc)
            ts_recent = _iso(now - timedelta(minutes=10))
            ts_old = _iso(now - timedelta(hours=30))
            ghost_id = "reborn-orphan-bot-527"

            with h.sql_conn() as conn:
                conn.execute("PRAGMA foreign_keys = OFF")
                conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (target_id,))
                cur = conn.cursor()
                # 1) Normal recent message to target_id -> will receive REAL bot ACK
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (sender_id, target_id, "real task payload", ts_recent, f"direct:{target_id}"),
                )
                real_msg_id = int(cur.lastrowid)

                # 2) Server-marked ephemeral message to target_id (25h+ old, sent within last 24h?
                #    Actually make a second recent quarantined_overflow OR backdate 25h for expired
                #    AND also insert a recent quarantined_overflow row within last 24h so overview 24h stats cover it!)
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                    (sender_id, target_id, "old server ephemeral notice", ts_old, f"direct:{target_id}"),
                )
                old_quar_id = int(cur.lastrowid)

                # 3) Recent quarantined_overflow row for target_id (within 24h window for executive_overview!)
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'quarantined_overflow', ?)",
                    (sender_id, target_id, "recent overflow ephemeral notice", ts_recent, f"direct:{target_id}"),
                )
                recent_quar_id = int(cur.lastrowid)

                # 4) Orphan message from human to ghost_id (sent 2h ago, inside 24h window AND past unanswered threshold)
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (human_id, ghost_id, "orphan human directive to ghost", _iso(now - timedelta(hours=2)), f"direct:{ghost_id}"),
                )
                orphan_msg_id = int(cur.lastrowid)
                conn.commit()

            # Deliver real_msg_id via real bot poll (this also sweeps old_quar_id -> quarantined_expired)
            st, poll_real = h.req("POST", "/poll-messages", {"id": target_id, "mark_delivered": True})
            self.assertEqual(st, 200, poll_real)
            self.assertEqual([int(m["id"]) for m in poll_real["messages"]], [real_msg_id])

            sse = h.sse_capture()
            try:
                # Dismiss BOTH orphans AND quarantined rows
                st, dis_orph = h.req("POST", "/api/queues/orphans/dismiss", {"confirm": True, "ids": [orphan_msg_id]})
                self.assertEqual(st, 200, dis_orph)
                self.assertEqual(dis_orph["dismissed"], 1)
                self.assertEqual(dis_orph["remaining_orphans"], 0)

                st, dis_quar = h.req(
                    "POST",
                    "/api/queues/bot-delivery/quarantine/dismiss",
                    {"confirm": True, "ids": [old_quar_id, recent_quar_id]},
                )
                self.assertEqual(st, 200, dis_quar)
                self.assertEqual(dis_quar["dismissed"], 2)
                self.assertEqual(dis_quar["remaining_quarantined"], 0)

                # 1) DB rows MUST still have delivered=0 and delivery_state='dismissed'
                with h.sql_conn() as conn:
                    rows = {
                        int(r["id"]): (int(r["delivered"]), r["delivery_state"])
                        for r in conn.execute("SELECT id, delivered, delivery_state FROM messages").fetchall()
                    }
                self.assertEqual(rows[real_msg_id], (1, "delivered"))
                self.assertEqual(rows[old_quar_id], (0, "dismissed"))
                self.assertEqual(rows[recent_quar_id], (0, "dismissed"))
                self.assertEqual(rows[orphan_msg_id], (0, "dismissed"))

                # 2) /poll-messages NEVER returns dismissed rows
                st, poll_after = h.req("POST", "/poll-messages", {"id": target_id, "mark_delivered": True})
                self.assertEqual(st, 200, poll_after)
                self.assertEqual(poll_after["messages"], [])

                # 3) MCP check_inbox NEVER returns dismissed rows
                st, mcp_inbox = h.req(
                    "POST",
                    f"/mcp?peer={urllib.parse.quote(target_id)}",
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "check_inbox", "arguments": {"peek": False}},
                    },
                    token=target_token,
                )
                self.assertEqual(st, 200, mcp_inbox)
                inbox_text = mcp_inbox["result"]["content"][0]["text"]
                inbox_payload = json.loads(inbox_text)
                self.assertEqual(inbox_payload["messages"], [])

                # 4) Explicit ACK endpoints (MCP ack_inbox, /api/ack-messages, /mark-message-delivered)
                #    MUST NEVER flip dismissed rows to delivered=1!
                st, mcp_ack = h.req(
                    "POST",
                    f"/mcp?peer={urllib.parse.quote(target_id)}",
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "ack_inbox", "arguments": {"message_ids": [old_quar_id, recent_quar_id]}},
                    },
                    token=target_token,
                )
                self.assertEqual(st, 200, mcp_ack)
                ack_payload = json.loads(mcp_ack["result"]["content"][0]["text"])
                self.assertEqual(ack_payload["acked_ids"], [])

                st, rest_ack = h.req(
                    "POST",
                    "/api/ack-messages",
                    {"peer_id": target_id, "ids": [old_quar_id, recent_quar_id]},
                )
                self.assertEqual(st, 200, rest_ack)
                self.assertEqual(rest_ack["acked"], 0)
                self.assertEqual(rest_ack["ids"], [])

                st, mark_res = h.req("POST", "/mark-message-delivered", {"id": recent_quar_id})
                self.assertEqual(st, 200, mark_res)

                with h.sql_conn() as conn:
                    for did in (old_quar_id, recent_quar_id, orphan_msg_id):
                        r = conn.execute("SELECT delivered, delivery_state FROM messages WHERE id = ?", (did,)).fetchone()
                        self.assertEqual((int(r["delivered"]), r["delivery_state"]), (0, "dismissed"))

                # 5) Re-register / reconnect a peer with the dismissed orphan's exact ID ->
                #    NEVER receives the dismissed orphan via /poll-messages or MCP check_inbox!
                with h.sql_conn() as conn:
                    conn.execute(
                        "INSERT INTO peers (id, pid, cwd, summary, role, status, registered_at, last_seen) VALUES (?, 0, '/tmp', '', 'peer', 'online', ?, ?)",
                        (ghost_id, _iso(now), _iso(now)),
                    )
                    conn.commit()
                st, ghost_hb = h.req("POST", "/heartbeat", {"id": ghost_id, "bridge_mode": "cloud"})
                self.assertEqual(st, 200, ghost_hb)
                st, ghost_poll = h.req("POST", "/poll-messages", {"id": ghost_id, "mark_delivered": True})
                self.assertEqual(st, 200, ghost_poll)
                self.assertEqual(ghost_poll["messages"], [])
                st, ghost_mcp = h.req(
                    "POST",
                    f"/mcp?peer={urllib.parse.quote(ghost_id)}",
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "check_inbox", "arguments": {"peek": False}},
                    },
                )
                self.assertEqual(st, 200, ghost_mcp)
                ghost_inbox = json.loads(ghost_mcp["result"]["content"][0]["text"])
                self.assertEqual(ghost_inbox["messages"], [])

                # ZERO message_delivered SSE events emitted during dismiss + ACK attempts + ghost reconnect!
                time.sleep(0.25)
                self.assertEqual(sse.delivered_events(), [])
            finally:
                sse.stop()

            # 6) Verify snapshot stats: delivery_rate counts ONLY the 1 real ACKed delivery out of 4 total messages
            #    (NEVER counting the 3 dismissed rows as delivered!) and messages_undelivered == 0,
            #    and unanswered_count == 0 for both target_id and ghost_id!
            st, snap = h.req("GET", "/api/snapshot")
            self.assertEqual(st, 200, snap)
            stats = snap["stats"]
            self.assertEqual(stats["messages_total"], 4)
            self.assertEqual(stats["messages_undelivered"], 0)
            self.assertAlmostEqual(stats["delivery_rate"], 1.0 / 4.0, places=6)

            peers_by_id = {p["id"]: p for p in snap["peers"]}
            self.assertEqual(peers_by_id[target_id]["undelivered_count"], 0)
            self.assertEqual(peers_by_id[ghost_id]["undelivered_count"], 0)
            self.assertEqual(peers_by_id[target_id]["unanswered_count"], 0)
            self.assertEqual(peers_by_id[ghost_id]["unanswered_count"], 0)

            # 7) Verify executive overview 24h delivery stats do NOT count dismissed rows as delivered!
            #    Within last 24h addressed to non-human peers: real_msg_id (delivered=1), recent_quar_id (dismissed),
            #    orphan_msg_id (dismissed, ghost_id now registered as non-human peer) -> 1 delivered out of 3 = 33.3%!
            st, overview = h.req("GET", "/api/executive-overview")
            self.assertEqual(st, 200, overview)
            last24 = overview["operations"]["last_24h"]
            self.assertEqual(last24["delivery_total_24h"], 3)
            self.assertEqual(last24["delivery_delivered_24h"], 1)
            self.assertAlmostEqual(last24["delivery_rate_pct"], 33.3, places=1)
        finally:
            h.close()


class OutboxRollbackCompatibilityTests(unittest.TestCase):
    def _run_preflight(self, db_path: Path, *args: str) -> tuple[int, dict[str, object]]:
        script = REPO_ROOT / "scripts" / "outbox_rollback_preflight.py"
        proc = subprocess.run(
            [sys.executable, str(script), "--db", str(db_path), *args],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        raw_out = (proc.stdout or "").strip()
        self.assertTrue(raw_out, f"empty stdout from preflight (rc={proc.returncode}, stderr={proc.stderr!r})")
        return proc.returncode, json.loads(raw_out)

    def test_rollback_preflight_seal_legacy_query_post_seal_insert_and_unseal_roundtrip(self) -> None:
        """Full emergency-rollback compatibility cycle:
        1) Dismiss orphan + quarantine expired & overflow ephemeral messages on #527 broker
           -> GET /api/queues/rollback-readiness and `preflight check` report
              `legacy_rollback_safe == False` with exact per-state counts.
        2) Stop broker & run `preflight seal` -> simulated pre-#527 legacy broker query
           (`SELECT id FROM messages WHERE delivered = 0`) returns 0 dismissed/quarantined
           rows while keeping active pending messages intact, and `check` exits 0.
        3) Insert post-seal messages (simulating activity during rollback), then run
           `preflight unseal` + restart #527 broker -> exact original `delivered = 0` +
           `delivery_state` (`dismissed` / `quarantined_*`) restored intact AND post-seal
           messages preserved untouched!"""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "rollback_compat.db"
            env = {
                "PEERS_BOT_OUTBOX_TTL_HOURS": "24",
                "PEERS_BOT_OUTBOX_MAX_PER_BOT": "1",
            }
            h1 = OutboxBrokerHarness(db_path=db_path, extra_env=env)
            h1.start()
            try:
                human_id = h1.create_human("CEO")
                sender = h1.register_peer("RollbackSenderBot", issue_peer_token=True)
                sender_id = sender["id"]
                sender_token = sender["peer_token"]
                target_id = h1.register_peer("RollbackTargetBot")["id"]
                now = datetime.now(timezone.utc)
                ts_old = _iso(now - timedelta(hours=36))
                ts_fresh = _iso(now - timedelta(minutes=10))

                # Auth guards on GET /api/queues/rollback-readiness
                st, _ = h1.req("GET", "/api/queues/rollback-readiness", token=None)
                self.assertEqual(st, 401)
                st, _ = h1.req("GET", "/api/queues/rollback-readiness", token=sender_token)
                self.assertEqual(st, 403)

                # Initially clean DB is legacy_rollback_safe == True
                st, init_rb = h1.req("GET", "/api/queues/rollback-readiness")
                self.assertEqual(st, 200, init_rb)
                self.assertTrue(init_rb["legacy_rollback_safe"])
                self.assertEqual(init_rb["unsealed_non_active_count"], 0)
                self.assertEqual(init_rb["sealed_count"], 0)
                self.assertEqual(init_rb["recommended_path"], "forward_fix_or_delivery_state_compat_broker")

                with h1.sql_conn() as conn:
                    conn.execute("PRAGMA foreign_keys = OFF")
                    conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (target_id,))
                    cur = conn.cursor()
                    # 1) Active pending CEO directive (MUST stay delivered=0 across seal/rollback/unseal)
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, target_id, "active CEO directive before rollback", ts_fresh, f"direct:{target_id}"),
                    )
                    active_ceo_id = int(cur.lastrowid)

                    # 2) Expired server-marked ephemeral notice -> will become quarantined_expired
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                        (sender_id, target_id, "expired ephemeral notice for rollback test", ts_old, f"direct:{target_id}"),
                    )
                    expired_id = int(cur.lastrowid)

                    # 3) Fresh server-marked ephemeral notice (with MAX=1 + active_ceo_id -> will become quarantined_overflow)
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, delivery_state, room_id) VALUES (?, ?, ?, ?, 0, 'ephemeral_pending', ?)",
                        (sender_id, target_id, "overflow ephemeral notice for rollback test", ts_fresh, f"direct:{target_id}"),
                    )
                    overflow_id = int(cur.lastrowid)

                    # 4) Legacy orphan -> will be dismissed via API
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, "deleted-ghost-peer-rb", "orphan to dismiss before rollback", ts_fresh, "direct:deleted-ghost-peer-rb"),
                    )
                    orphan_id = int(cur.lastrowid)
                    conn.commit()

                # Trigger sweep via peek poll (expired_id -> quarantined_expired, overflow_id -> quarantined_overflow)
                st, peek = h1.req("POST", "/poll-messages", {"id": target_id, "mark_delivered": False})
                self.assertEqual(st, 200, peek)
                self.assertEqual(
                    peek.get("outbox_sweep"),
                    {"quarantined_expired_count": 1, "quarantined_overflow_count": 1},
                )
                self.assertEqual([int(m["id"]) for m in peek["messages"]], [active_ceo_id])

                # Dismiss orphan -> delivered=0, delivery_state='dismissed'
                st, dis = h1.req("POST", "/api/queues/orphans/dismiss", {"confirm": True, "ids": [orphan_id]})
                self.assertEqual(st, 200, dis)
                self.assertEqual(dis["dismissed"], 1)

                # GET /api/queues/rollback-readiness MUST report legacy_rollback_safe == False with exact counts!
                st, rb = h1.req("GET", "/api/queues/rollback-readiness")
                self.assertEqual(st, 200, rb)
                self.assertFalse(rb["legacy_rollback_safe"])
                self.assertEqual(rb["unsealed_non_active_count"], 3)
                self.assertEqual(
                    rb["by_state"],
                    {"dismissed": 1, "quarantined_expired": 1, "quarantined_overflow": 1},
                )
                self.assertEqual(rb["sealed_count"], 0)
                self.assertEqual(rb["recommended_path"], "forward_fix_or_delivery_state_compat_broker")
                self.assertIn("delivery-only fence", rb["emergency_fence_limitation"])
                self.assertIn("delivered=1", rb["emergency_fence_limitation"])
                self.assertIn("--confirm-service-stopped-and-backed-up", rb["recommended_action"])
            finally:
                h1.stop()

            # Read-only CLI `check` MUST exit 2 with exact counts!
            rc, chk_before = self._run_preflight(db_path, "check")
            self.assertEqual(rc, 2, chk_before)
            self.assertFalse(chk_before["legacy_rollback_safe"])
            self.assertEqual(chk_before["unsealed_non_active_count"], 3)
            self.assertEqual(
                chk_before["by_state"],
                {"dismissed": 1, "quarantined_expired": 1, "quarantined_overflow": 1},
            )
            self.assertIn("delivery-only fence", str(chk_before["emergency_fence_limitation"]))

            # `seal` WITHOUT --confirm-service-stopped-and-backed-up MUST fail non-zero with ZERO mutations!
            rc, seal_refused = self._run_preflight(db_path, "seal", "--reason", "missing_confirm")
            self.assertNotEqual(rc, 0, seal_refused)
            self.assertFalse(seal_refused["ok"])
            self.assertEqual(seal_refused["required_flag"], "--confirm-service-stopped-and-backed-up")
            rc, chk_still_unsealed = self._run_preflight(db_path, "check")
            self.assertEqual(rc, 2, chk_still_unsealed)
            self.assertEqual(chk_still_unsealed["unsealed_non_active_count"], 3)
            self.assertEqual(chk_still_unsealed["sealed_count"], 0)

            # Run `seal` atomically with explicit operator confirmation flag
            rc, seal_res = self._run_preflight(
                db_path,
                "seal",
                "--reason",
                "emergency_downgrade_test",
                "--confirm-service-stopped-and-backed-up",
            )
            self.assertEqual(rc, 0, seal_res)
            self.assertTrue(seal_res["legacy_rollback_safe"])
            self.assertEqual(seal_res["sealed_now"], 3)
            self.assertEqual(seal_res["sealed_count"], 3)
            self.assertEqual(seal_res["unsealed_non_active_count"], 0)
            self.assertEqual(
                seal_res["sealed_ids"],
                sorted([expired_id, overflow_id, orphan_id]),
            )

            # Repeat `seal` -> strictly idempotent (0 newly sealed, 3 total sealed)
            rc, seal_again = self._run_preflight(
                db_path,
                "seal",
                "--confirm-service-stopped-and-backed-up",
            )
            self.assertEqual(rc, 0, seal_again)
            self.assertEqual(seal_again["sealed_now"], 0)
            self.assertEqual(seal_again["sealed_count"], 3)

            # CLI `check` now exits 0 (legacy_rollback_safe == True)
            rc, chk_sealed = self._run_preflight(db_path, "check")
            self.assertEqual(rc, 0, chk_sealed)
            self.assertTrue(chk_sealed["legacy_rollback_safe"])
            self.assertEqual(chk_sealed["unsealed_non_active_count"], 0)
            self.assertEqual(chk_sealed["sealed_count"], 3)

            # Simulated pre-#527 legacy broker query (`SELECT id FROM messages WHERE delivered = 0`)
            # MUST return 0 dismissed/quarantined rows while keeping active pending message intact!
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                legacy_undelivered_ids = [
                    int(r["id"])
                    for r in conn.execute("SELECT id FROM messages WHERE delivered = 0 ORDER BY id ASC").fetchall()
                ]
                self.assertEqual(legacy_undelivered_ids, [active_ceo_id])
                self.assertNotIn(orphan_id, legacy_undelivered_ids)
                self.assertNotIn(expired_id, legacy_undelivered_ids)
                self.assertNotIn(overflow_id, legacy_undelivered_ids)

                # Verify fence table recorded exact original_delivery_state, sealed_delivered=1,
                # and non-empty 64-hex SHA-256 message_fingerprint for all 3 fenced rows
                fence_rows = conn.execute(
                    """SELECT message_id, original_delivery_state, sealed_delivered, message_fingerprint
                       FROM outbox_rollback_fence""",
                ).fetchall()
                fence_map = {int(r["message_id"]): str(r["original_delivery_state"]) for r in fence_rows}
                self.assertEqual(
                    fence_map,
                    {
                        orphan_id: "dismissed",
                        expired_id: "quarantined_expired",
                        overflow_id: "quarantined_overflow",
                    },
                )
                for r in fence_rows:
                    self.assertEqual(int(r["sealed_delivered"]), 1)
                    fp = str(r["message_fingerprint"])
                    self.assertEqual(len(fp), 64, f"expected sha256 hex fingerprint, got {fp!r}")

                # Simulate post-seal activity on legacy broker: insert BOTH an undelivered message
                # AND a delivered message (legacy broker does not set delivery_state).
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (human_id, target_id, "post-seal pending message during rollback", _iso(datetime.now(timezone.utc)), f"direct:{target_id}"),
                )
                post_seal_pending_id = int(cur.lastrowid)
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 1, ?)",
                    (human_id, target_id, "post-seal delivered message during rollback", _iso(datetime.now(timezone.utc)), f"direct:{target_id}"),
                )
                post_seal_delivered_id = int(cur.lastrowid)
                conn.commit()

            # `unseal` WITHOUT --confirm-service-stopped-and-backed-up MUST fail non-zero with ZERO mutations!
            rc, unseal_refused = self._run_preflight(db_path, "unseal")
            self.assertNotEqual(rc, 0, unseal_refused)
            self.assertFalse(unseal_refused["ok"])
            self.assertEqual(unseal_refused["required_flag"], "--confirm-service-stopped-and-backed-up")
            rc, chk_still_sealed = self._run_preflight(db_path, "check")
            self.assertEqual(rc, 0, chk_still_sealed)
            self.assertEqual(chk_still_sealed["sealed_count"], 3)

            # Return to #527+: run `unseal` atomically with explicit operator confirmation flag
            rc, unseal_res = self._run_preflight(
                db_path,
                "unseal",
                "--confirm-service-stopped-and-backed-up",
            )
            self.assertEqual(rc, 0, unseal_res)
            self.assertEqual(unseal_res["unsealed_now"], 3)
            self.assertEqual(unseal_res["remaining_sealed_count"], 0)
            self.assertEqual(unseal_res["unsealed_non_active_count"], 3)
            self.assertEqual(
                unseal_res["unsealed_now_by_state"],
                {"dismissed": 1, "quarantined_expired": 1, "quarantined_overflow": 1},
            )

            # Repeat `unseal` -> strictly idempotent
            rc, unseal_again = self._run_preflight(
                db_path,
                "unseal",
                "--confirm-service-stopped-and-backed-up",
            )
            self.assertEqual(rc, 0, unseal_again)
            self.assertEqual(unseal_again["unsealed_now"], 0)
            self.assertEqual(unseal_again["remaining_sealed_count"], 0)

            # Restart #527 broker on the unsealed DB and verify EVERYTHING!
            h2 = OutboxBrokerHarness(db_path=db_path, extra_env=env)
            h2.start()
            try:
                with h2.sql_conn() as conn:
                    rows = {
                        int(r["id"]): (int(r["delivered"]), r["delivery_state"])
                        for r in conn.execute("SELECT id, delivered, delivery_state FROM messages").fetchall()
                    }
                # Exact original non-active rows restored with delivered=0 + original delivery_state
                self.assertEqual(rows[orphan_id], (0, "dismissed"))
                self.assertEqual(rows[expired_id], (0, "quarantined_expired"))
                self.assertEqual(rows[overflow_id], (0, "quarantined_overflow"))
                # Pre-seal active message and post-seal new messages preserved untouched!
                self.assertEqual(rows[active_ceo_id], (0, ""))
                self.assertEqual(rows[post_seal_pending_id], (0, ""))
                self.assertEqual(rows[post_seal_delivered_id], (1, ""))

                # #527 broker readiness endpoint reflects exact restored state
                st, rb2 = h2.req("GET", "/api/queues/rollback-readiness")
                self.assertEqual(st, 200, rb2)
                self.assertFalse(rb2["legacy_rollback_safe"])
                self.assertEqual(rb2["unsealed_non_active_count"], 3)
                self.assertEqual(rb2["sealed_count"], 0)
                self.assertEqual(
                    rb2["by_state"],
                    {"dismissed": 1, "quarantined_expired": 1, "quarantined_overflow": 1},
                )

                # #527 bot poll delivers ONLY active_ceo_id + post_seal_pending_id (NEVER dismissed/quarantined!)
                st, poll2 = h2.req("POST", "/poll-messages", {"id": target_id, "mark_delivered": True})
                self.assertEqual(st, 200, poll2)
                self.assertEqual(
                    [int(m["id"]) for m in poll2["messages"]],
                    sorted([active_ceo_id, post_seal_pending_id]),
                )

                # #527 bot-delivery queue shows 0 orphans and exact 2 quarantined items intact
                st, q2 = h2.req("GET", "/api/queues/bot-delivery")
                self.assertEqual(st, 200, q2)
                self.assertEqual(q2["orphan_total"], 0)
                self.assertEqual(q2["quarantined_total"], 2)
                self.assertEqual(
                    sorted(int(it["message_id"]) for it in q2["quarantined"]),
                    sorted([expired_id, overflow_id]),
                )
            finally:
                h2.close()

    def _create_sealed_cas_fixture(self, db_path: Path) -> tuple[int, int, int]:
        """Create a minimal DB with 2 sealed fenced rows (first_id, second_id) and 1 active row."""
        ts = _iso(datetime.now(timezone.utc) - timedelta(hours=30))
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                """CREATE TABLE messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    from_id TEXT NOT NULL,
                    to_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    delivered INTEGER NOT NULL DEFAULT 0,
                    room_id TEXT DEFAULT '',
                    delivery_state TEXT DEFAULT ''
                )""",
            )
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id, delivery_state) VALUES (?, ?, ?, ?, 0, ?, ?)",
                ("bot-a", "bot-b", "quarantined expired msg", ts, "direct:bot-b", "quarantined_expired"),
            )
            first_id = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id, delivery_state) VALUES (?, ?, ?, ?, 0, ?, ?)",
                ("ceo", "ghost-peer", "dismissed orphan msg", ts, "direct:ghost-peer", "dismissed"),
            )
            second_id = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id, delivery_state) VALUES (?, ?, ?, ?, 0, ?, ?)",
                ("ceo", "bot-b", "active pending directive", ts, "direct:bot-b", ""),
            )
            active_id = int(cur.lastrowid)
            conn.commit()

        rc, seal_res = self._run_preflight(
            db_path,
            "seal",
            "--confirm-service-stopped-and-backed-up",
        )
        self.assertEqual(rc, 0, seal_res)
        self.assertEqual(seal_res["sealed_now"], 2)
        self.assertEqual(seal_res["sealed_ids"], [first_id, second_id])
        return first_id, second_id, active_id

    def test_unseal_cas_aborts_atomically_when_fenced_message_deleted_or_missing(self) -> None:
        """Negative CAS #1: If one fenced row is deleted during rollback, `unseal` MUST
        rollback the entire transaction (exit 3), leave the second valid fenced row sealed,
        and preserve ALL rows in `outbox_rollback_fence` untouched."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cas_missing.db"
            first_id, second_id, active_id = self._create_sealed_cas_fixture(db_path)

            with sqlite3.connect(db_path) as conn:
                conn.execute("DELETE FROM messages WHERE id = ?", (first_id,))
                conn.commit()

            rc, res = self._run_preflight(
                db_path,
                "unseal",
                "--confirm-service-stopped-and-backed-up",
            )
            self.assertEqual(rc, 3, res)
            self.assertFalse(res["ok"])
            self.assertTrue(res["rolled_back"])
            self.assertEqual(res["missing_ids"], [first_id])
            self.assertEqual(res["fingerprint_mismatches"], [])
            self.assertEqual(res["state_mismatches"], [])

            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                # Second valid fenced row MUST stay sealed (delivered=1)!
                row2 = conn.execute(
                    "SELECT delivered, delivery_state FROM messages WHERE id = ?",
                    (second_id,),
                ).fetchone()
                self.assertEqual((int(row2["delivered"]), row2["delivery_state"]), (1, "dismissed"))
                # Active row untouched
                row_act = conn.execute(
                    "SELECT delivered, delivery_state FROM messages WHERE id = ?",
                    (active_id,),
                ).fetchone()
                self.assertEqual((int(row_act["delivered"]), row_act["delivery_state"]), (0, ""))
                # Fence table MUST remain 100% intact (both rows preserved)
                fence_ids = [
                    int(r["message_id"])
                    for r in conn.execute("SELECT message_id FROM outbox_rollback_fence ORDER BY message_id ASC").fetchall()
                ]
                self.assertEqual(fence_ids, [first_id, second_id])

    def test_unseal_cas_aborts_atomically_when_fenced_message_modified_reused_or_missing_fingerprint(self) -> None:
        """Negative CAS #2: If a fenced row's text or from_id is modified/reused, OR if a
        fence row lacks a non-empty fingerprint, `unseal` MUST fail-closed (exit 3), roll back
        atomically, keep every fenced row sealed, and preserve `outbox_rollback_fence`."""
        # Subcase 2a: text altered
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cas_text_changed.db"
            first_id, second_id, _ = self._create_sealed_cas_fixture(db_path)

            with sqlite3.connect(db_path) as conn:
                conn.execute("UPDATE messages SET text = ? WHERE id = ?", ("tampered/reused text", first_id))
                conn.commit()

            rc, res = self._run_preflight(db_path, "unseal", "--confirm-service-stopped-and-backed-up")
            self.assertEqual(rc, 3, res)
            self.assertFalse(res["ok"])
            self.assertEqual(res["missing_ids"], [])
            self.assertEqual(res["state_mismatches"], [])
            self.assertEqual([m["message_id"] for m in res["fingerprint_mismatches"]], [first_id])
            self.assertEqual(res["fingerprint_mismatches"][0]["reason"], "fingerprint_mismatch")

            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                rows = {
                    int(r["id"]): (int(r["delivered"]), r["delivery_state"])
                    for r in conn.execute("SELECT id, delivered, delivery_state FROM messages WHERE id IN (?, ?)", (first_id, second_id)).fetchall()
                }
                self.assertEqual(rows[first_id], (1, "quarantined_expired"))
                self.assertEqual(rows[second_id], (1, "dismissed"))
                fence_count = int(conn.execute("SELECT COUNT(*) FROM outbox_rollback_fence").fetchone()[0])
                self.assertEqual(fence_count, 2)

        # Subcase 2b: from_id altered (simulated ID reuse)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cas_from_changed.db"
            first_id, second_id, _ = self._create_sealed_cas_fixture(db_path)

            with sqlite3.connect(db_path) as conn:
                conn.execute("UPDATE messages SET from_id = ? WHERE id = ?", ("different-sender", first_id))
                conn.commit()

            rc, res = self._run_preflight(db_path, "unseal", "--confirm-service-stopped-and-backed-up")
            self.assertEqual(rc, 3, res)
            self.assertFalse(res["ok"])
            self.assertEqual([m["message_id"] for m in res["fingerprint_mismatches"]], [first_id])

            with sqlite3.connect(db_path) as conn:
                self.assertEqual(
                    int(conn.execute("SELECT delivered FROM messages WHERE id = ?", (second_id,)).fetchone()[0]),
                    1,
                )
                self.assertEqual(
                    int(conn.execute("SELECT COUNT(*) FROM outbox_rollback_fence").fetchone()[0]),
                    2,
                )

        # Subcase 2c: legacy/corrupt fence row with empty message_fingerprint -> fail-closed
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cas_empty_fp.db"
            first_id, second_id, _ = self._create_sealed_cas_fixture(db_path)

            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    "UPDATE outbox_rollback_fence SET message_fingerprint = '' WHERE message_id = ?",
                    (first_id,),
                )
                conn.commit()

            rc, res = self._run_preflight(db_path, "unseal", "--confirm-service-stopped-and-backed-up")
            self.assertEqual(rc, 3, res)
            self.assertFalse(res["ok"])
            self.assertEqual([m["message_id"] for m in res["fingerprint_mismatches"]], [first_id])
            self.assertEqual(res["fingerprint_mismatches"][0]["reason"], "empty_stored_fingerprint")

            with sqlite3.connect(db_path) as conn:
                self.assertEqual(
                    int(conn.execute("SELECT delivered FROM messages WHERE id = ?", (second_id,)).fetchone()[0]),
                    1,
                )
                self.assertEqual(
                    int(conn.execute("SELECT COUNT(*) FROM outbox_rollback_fence").fetchone()[0]),
                    2,
                )

    def test_unseal_cas_aborts_atomically_when_delivery_state_or_delivered_altered(self) -> None:
        """Negative CAS #3: If a fenced row's `delivery_state` OR `delivered` is altered,
        `unseal` MUST roll back atomically (exit 3), leave the second valid fenced row sealed,
        and preserve ALL rows in `outbox_rollback_fence` untouched."""
        # Subcase 3a: delivery_state altered
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cas_state_changed.db"
            first_id, second_id, _ = self._create_sealed_cas_fixture(db_path)

            with sqlite3.connect(db_path) as conn:
                conn.execute("UPDATE messages SET delivery_state = 'delivered' WHERE id = ?", (first_id,))
                conn.commit()

            rc, res = self._run_preflight(db_path, "unseal", "--confirm-service-stopped-and-backed-up")
            self.assertEqual(rc, 3, res)
            self.assertFalse(res["ok"])
            self.assertEqual(res["missing_ids"], [])
            self.assertEqual(res["fingerprint_mismatches"], [])
            self.assertEqual([m["message_id"] for m in res["state_mismatches"]], [first_id])
            self.assertEqual(res["state_mismatches"][0]["expected_delivery_state"], "quarantined_expired")
            self.assertEqual(res["state_mismatches"][0]["actual_delivery_state"], "delivered")

            with sqlite3.connect(db_path) as conn:
                self.assertEqual(
                    int(conn.execute("SELECT delivered FROM messages WHERE id = ?", (second_id,)).fetchone()[0]),
                    1,
                )
                self.assertEqual(
                    int(conn.execute("SELECT COUNT(*) FROM outbox_rollback_fence").fetchone()[0]),
                    2,
                )

        # Subcase 3b: delivered altered from 1 to 0
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cas_delivered_changed.db"
            first_id, second_id, _ = self._create_sealed_cas_fixture(db_path)

            with sqlite3.connect(db_path) as conn:
                conn.execute("UPDATE messages SET delivered = 0 WHERE id = ?", (first_id,))
                conn.commit()

            rc, res = self._run_preflight(db_path, "unseal", "--confirm-service-stopped-and-backed-up")
            self.assertEqual(rc, 3, res)
            self.assertFalse(res["ok"])
            self.assertEqual(res["missing_ids"], [])
            self.assertEqual(res["fingerprint_mismatches"], [])
            self.assertEqual([m["message_id"] for m in res["state_mismatches"]], [first_id])
            self.assertEqual(res["state_mismatches"][0]["expected_delivered"], 1)
            self.assertEqual(res["state_mismatches"][0]["actual_delivered"], 0)

            with sqlite3.connect(db_path) as conn:
                self.assertEqual(
                    int(conn.execute("SELECT delivered FROM messages WHERE id = ?", (second_id,)).fetchone()[0]),
                    1,
                )
                self.assertEqual(
                    int(conn.execute("SELECT COUNT(*) FROM outbox_rollback_fence").fetchone()[0]),
                    2,
                )


class QueueDashboardUiContractTests(unittest.TestCase):
    def test_orphan_and_quarantine_ui_wiring_and_gate_hygiene(self) -> None:
        js_07d = (REPO_ROOT / "web/dashboard/js/07d-exec-drilldown-queues.js").read_text(encoding="utf-8")
        js_07e = (REPO_ROOT / "web/dashboard/js/07e-exec-detail-workspace.js").read_text(encoding="utf-8")
        js_07f = (REPO_ROOT / "web/dashboard/js/07f-exec-detail-queues.js").read_text(encoding="utf-8")
        built_html = (REPO_ROOT / "dashboard.html").read_text(encoding="utf-8")

        # 1) Orphan dismiss UI hooks
        self.assertIn("execOrphanDismissAllBtn", js_07f)
        self.assertIn("data-dismiss-all-orphans", js_07f)
        self.assertIn("data-dismiss-orphan-id", js_07f)
        self.assertIn("openExecConfirmModal('orphan_dismiss'", js_07f)
        self.assertIn("execOrphanDismissConfirmBox", js_07e)
        self.assertIn("/api/queues/orphans/dismiss", js_07d)

        # 2) Recoverable Quarantine UI hooks (confirm-gated restore + dismiss)
        self.assertIn("execBotQuarantineSection", js_07f)
        self.assertIn("execQuarantineRestoreAllBtn", js_07f)
        self.assertIn("execQuarantineDismissAllBtn", js_07f)
        self.assertIn("data-restore-quarantine-id", js_07f)
        self.assertIn("data-dismiss-quarantine-id", js_07f)
        self.assertIn("openExecConfirmModal('quarantine_restore'", js_07f)
        self.assertIn("openExecConfirmModal('quarantine_dismiss'", js_07f)
        self.assertIn("execQuarantineRestoreConfirmBox", js_07e)
        self.assertIn("execQuarantineDismissConfirmBox", js_07e)
        self.assertIn("async function executeExecQuarantineRestore()", js_07d)
        self.assertIn("async function executeExecQuarantineDismiss()", js_07d)
        self.assertIn("/api/queues/bot-delivery/quarantine/restore", js_07d)
        self.assertIn("/api/queues/bot-delivery/quarantine/dismiss", js_07d)

        # 3) Built dashboard.html includes all UI hooks
        for needle in (
            "execOrphanDismissAllBtn",
            "execOrphanDismissConfirmBox",
            "execBotQuarantineSection",
            "execQuarantineRestoreConfirmBox",
            "execQuarantineDismissConfirmBox",
            "/api/queues/orphans/dismiss",
            "/api/queues/bot-delivery/quarantine/restore",
            "/api/queues/bot-delivery/quarantine/dismiss",
        ):
            self.assertIn(needle, built_html)

        # 4) UI Gate hygiene: <2,500 lines, trailing newline, zero innerHTML, zero em dash
        for rel in (
            "web/dashboard/js/07d-exec-drilldown-queues.js",
            "web/dashboard/js/07e-exec-detail-workspace.js",
            "web/dashboard/js/07f-exec-detail-queues.js",
        ):
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertLess(len(text.splitlines()), 2500, f"{rel} exceeded 2,500 line cap")
            self.assertTrue(text.endswith("\n"), f"{rel} missing trailing newline")
            self.assertNotIn("innerHTML", text, f"{rel} must not use innerHTML")
            self.assertNotIn("\u2014", text, f"{rel} must not introduce em dashes")


if __name__ == "__main__":
    unittest.main()
