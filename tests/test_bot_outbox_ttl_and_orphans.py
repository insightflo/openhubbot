"""Tests for Issue #215: Bot Outbox TTL/Cap, Reconnect Bounded Batch Drain & Legacy Orphan Dismiss.

Covers:
1. POST /api/queues/orphans/dismiss (confirm guard, auth guard, selective ids + dismiss all,
   preserves chat history, never touches active bots or human unread, activity audit).
2. PEERS_BOT_OUTBOX_TTL_HOURS expiration (expires stale bot undelivered rows with
   delivery_state='expired', preserves history, never touches human unread or fresh bot rows,
   disabled when 0).
3. PEERS_BOT_OUTBOX_MAX_PER_BOT offline/degraded cap (keeps newest MAX pending, compacts older
   overflow with delivery_state='compacted', applies to offline and degraded bots, never caps
   healthy online bots or human unread).
4. Reconnect bounded batch drain (offline -> online runs sweep BEFORE status flip, returns
   outbox_sweep metadata + capped batch with has_more/remaining_count/next_after_id, supports
   heartbeat-first reconnect and PEERS_POLL_DEFAULT_LIMIT=0 opt-out).
5. Upgrade migration on a pre-existing SQLite DB without `delivery_state` column.
6. Web dashboard orphan dismiss UI presence, confirm-modal wiring & UI Gate hygiene.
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

    def test_orphan_dismiss_guards_selective_and_all_preserve_history(self) -> None:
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
        # Settled orphans keep full text and get delivery_state='dismissed'
        for oid in orphan_ids[:2]:
            self.assertEqual(rows[oid][0], 1)
            self.assertEqual(rows[oid][1], "dismissed")
            self.assertTrue(rows[oid][2].startswith("orphan msg"))
        # Remaining orphans still pending
        for oid in orphan_ids[2:]:
            self.assertEqual(rows[oid][0], 0)
        # Active bot & human messages strictly untouched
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

        # 6) Verify chat history rows preserved (zero DELETE), active bot/human still unread,
        #    and audit activity events recorded.
        with self.h.sql_conn() as conn:
            total_msgs = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            self.assertEqual(total_msgs, 6)
            bot_deliv = int(conn.execute("SELECT delivered FROM messages WHERE id = ?", (active_bot_msg_id,)).fetchone()[0])
            human_deliv = int(conn.execute("SELECT delivered FROM messages WHERE id = ?", (human_msg_id,)).fetchone()[0])
            self.assertEqual(bot_deliv, 0)
            self.assertEqual(human_deliv, 0)
            audit_rows = conn.execute(
                "SELECT kind, payload_json FROM activity_events WHERE kind = 'queue_orphan_dismiss' ORDER BY seq ASC",
            ).fetchall()
            self.assertEqual(len(audit_rows), 2)
            p1 = json.loads(audit_rows[0]["payload_json"])
            p2 = json.loads(audit_rows[1]["payload_json"])
            self.assertEqual(p1["dismissed"], 2)
            self.assertEqual(p2["dismissed"], 2)

        # Queue endpoint confirms 0 orphans while active bot queue still has 1
        st, bot_q = self.h.req("GET", "/api/queues/bot-delivery")
        self.assertEqual(st, 200)
        self.assertEqual(bot_q["orphan_total"], 0)
        self.assertEqual(bot_q["total"], 1)


class BotOutboxTtlCapAndBatchDrainTests(unittest.TestCase):
    def test_ttl_expiration_and_human_protection(self) -> None:
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "6",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "50",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            bot = h.register_peer("TtlBot")
            bot_id = bot["id"]
            now = datetime.now(timezone.utc)

            with h.sql_conn() as conn:
                conn.execute("PRAGMA foreign_keys = OFF")
                cur = conn.cursor()
                old_bot_ids: list[int] = []
                for i in range(3):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, bot_id, f"stale bot msg {i}", _iso(now - timedelta(hours=8 + i)), f"direct:{bot_id}"),
                    )
                    old_bot_ids.append(int(cur.lastrowid))
                fresh_bot_ids: list[int] = []
                for i in range(2):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, bot_id, f"fresh bot msg {i}", _iso(now - timedelta(minutes=10 - i)), f"direct:{bot_id}"),
                    )
                    fresh_bot_ids.append(int(cur.lastrowid))
                # Very old human unread message MUST NEVER be expired
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (bot_id, human_id, "very old human msg", _iso(now - timedelta(days=5)), f"direct:{bot_id}"),
                )
                old_human_id = int(cur.lastrowid)
                # Old orphan message is NOT swept by bot outbox TTL
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (bot_id, "dashboard", "old legacy orphan", _iso(now - timedelta(days=5)), "direct:dashboard"),
                )
                old_orphan_id = int(cur.lastrowid)
                conn.commit()

            st, poll = h.req("POST", "/poll-messages", {"id": bot_id, "mark_delivered": False})
            self.assertEqual(st, 200, poll)
            self.assertEqual([m["id"] for m in poll["messages"]], fresh_bot_ids)
            self.assertEqual(poll.get("outbox_sweep"), {"expired_count": 3, "compacted_count": 0})

            with h.sql_conn() as conn:
                rows = {
                    int(r["id"]): (int(r["delivered"]), r["delivery_state"], r["text"])
                    for r in conn.execute("SELECT id, delivered, delivery_state, text FROM messages").fetchall()
                }
            for oid in old_bot_ids:
                self.assertEqual(rows[oid][0], 1)
                self.assertEqual(rows[oid][1], "expired")
                self.assertTrue(rows[oid][2].startswith("stale bot msg"))
            for fid in fresh_bot_ids:
                self.assertEqual(rows[fid][0], 0)
            self.assertEqual(rows[old_human_id][0], 0)
            self.assertEqual(rows[old_orphan_id][0], 0)
        finally:
            h.close()

    def test_ttl_zero_disables_expiration(self) -> None:
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "0",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "0",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            bot = h.register_peer("NoTtlBot")
            bot_id = bot["id"]
            now = datetime.now(timezone.utc)
            with h.sql_conn() as conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                    (human_id, bot_id, "ancient msg", _iso(now - timedelta(days=30)), f"direct:{bot_id}"),
                )
                msg_id = int(cur.lastrowid)
                conn.commit()
            st, poll = h.req("POST", "/poll-messages", {"id": bot_id, "mark_delivered": False})
            self.assertEqual(st, 200)
            self.assertEqual([m["id"] for m in poll["messages"]], [msg_id])
            self.assertNotIn("outbox_sweep", poll)
        finally:
            h.close()

    def test_offline_and_degraded_per_bot_cap_preserves_newest_and_never_caps_humans_or_healthy(self) -> None:
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "24",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "5",
            "PEERS_POLL_DEFAULT_LIMIT": "20",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            off_bot = h.register_peer("OfflineCapBot")["id"]
            deg_bot = h.register_peer("DegradedCapBot", backend_status="degraded")["id"]
            ok_bot = h.register_peer("HealthyOnlineBot", backend_status="ok")["id"]
            now = datetime.now(timezone.utc)

            with h.sql_conn() as conn:
                conn.execute("UPDATE peers SET status = 'offline' WHERE id = ?", (off_bot,))
                cur = conn.cursor()
                off_ids: list[int] = []
                deg_ids: list[int] = []
                ok_ids: list[int] = []
                human_ids: list[int] = []
                for i in range(9):
                    ts = _iso(now - timedelta(minutes=20 - i))
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, off_bot, f"off {i}", ts, f"direct:{off_bot}"),
                    )
                    off_ids.append(int(cur.lastrowid))
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, deg_bot, f"deg {i}", ts, f"direct:{deg_bot}"),
                    )
                    deg_ids.append(int(cur.lastrowid))
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, ok_bot, f"ok {i}", ts, f"direct:{ok_bot}"),
                    )
                    ok_ids.append(int(cur.lastrowid))
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (ok_bot, human_id, f"human {i}", ts, f"direct:{ok_bot}"),
                    )
                    human_ids.append(int(cur.lastrowid))
                conn.commit()

            # Offline bot reconnect poll compacts oldest 4, keeps newest 5
            st, off_poll = h.req("POST", "/poll-messages", {"id": off_bot, "mark_delivered": False})
            self.assertEqual(st, 200, off_poll)
            self.assertEqual([m["id"] for m in off_poll["messages"]], off_ids[-5:])
            self.assertEqual(off_poll.get("outbox_sweep"), {"expired_count": 0, "compacted_count": 4})

            # Degraded online bot poll ALSO compacts oldest 4, keeps newest 5
            st, deg_poll = h.req("POST", "/poll-messages", {"id": deg_bot, "mark_delivered": False})
            self.assertEqual(st, 200, deg_poll)
            self.assertEqual([m["id"] for m in deg_poll["messages"]], deg_ids[-5:])
            self.assertEqual(deg_poll.get("outbox_sweep"), {"expired_count": 0, "compacted_count": 4})

            # Healthy online bot is NOT compacted: receives all 9 fresh messages
            st, ok_poll = h.req("POST", "/poll-messages", {"id": ok_bot, "mark_delivered": False})
            self.assertEqual(st, 200, ok_poll)
            self.assertEqual([m["id"] for m in ok_poll["messages"]], ok_ids)
            self.assertNotIn("outbox_sweep", ok_poll)

            # Verify compacted delivery_state, zero row deletion, and human unread untouched
            with h.sql_conn() as conn:
                compacted = [
                    int(r[0])
                    for r in conn.execute(
                        "SELECT id FROM messages WHERE delivered = 1 AND delivery_state = 'compacted' ORDER BY id ASC",
                    ).fetchall()
                ]
                self.assertEqual(sorted(compacted), sorted(off_ids[:4] + deg_ids[:4]))
                human_undelivered = int(
                    conn.execute("SELECT COUNT(*) FROM messages WHERE to_id = ? AND delivered = 0", (human_id,)).fetchone()[0],
                )
                self.assertEqual(human_undelivered, 9)
                total_rows = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
                self.assertEqual(total_rows, 36)
        finally:
            h.close()

    def test_reconnect_bounded_batch_drain_and_heartbeat_pre_sweep(self) -> None:
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "12",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "25",
            "PEERS_POLL_DEFAULT_LIMIT": "10",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            bot_poll = h.register_peer("ReconnectPollBot")["id"]
            bot_hb = h.register_peer("ReconnectHbBot")["id"]
            now = datetime.now(timezone.utc)

            with h.sql_conn() as conn:
                conn.execute("UPDATE peers SET status = 'offline' WHERE id IN (?, ?)", (bot_poll, bot_hb))
                cur = conn.cursor()
                # bot_poll: 5 expired (>12h) + 35 fresh -> sweep settles 5 expired + 10 compacted = 25 remaining
                poll_expired: list[int] = []
                for i in range(5):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, bot_poll, f"exp {i}", _iso(now - timedelta(hours=20 - i)), f"direct:{bot_poll}"),
                    )
                    poll_expired.append(int(cur.lastrowid))
                poll_fresh: list[int] = []
                for i in range(35):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, bot_poll, f"fresh {i}", _iso(now - timedelta(minutes=60 - i)), f"direct:{bot_poll}"),
                    )
                    poll_fresh.append(int(cur.lastrowid))

                # bot_hb: 3 expired + 30 fresh -> heartbeat reconnect sweeps 3 expired + 5 compacted = 25 remaining
                hb_fresh: list[int] = []
                for i in range(3):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, bot_hb, f"hb exp {i}", _iso(now - timedelta(hours=18 - i)), f"direct:{bot_hb}"),
                    )
                for i in range(30):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, bot_hb, f"hb fresh {i}", _iso(now - timedelta(minutes=50 - i)), f"direct:{bot_hb}"),
                    )
                    hb_fresh.append(int(cur.lastrowid))
                conn.commit()

            kept_poll = poll_fresh[-25:]

            # Batch 1 (default limit=10, no bomb delivery!)
            st, b1 = h.req("POST", "/poll-messages", {"id": bot_poll})
            self.assertEqual(st, 200, b1)
            self.assertEqual(b1.get("outbox_sweep"), {"expired_count": 5, "compacted_count": 10})
            self.assertEqual([m["id"] for m in b1["messages"]], kept_poll[:10])
            self.assertTrue(b1["has_more"])
            self.assertEqual(b1["remaining_count"], 15)
            self.assertEqual(b1["next_after_id"], kept_poll[9])

            # Batch 2
            st, b2 = h.req("POST", "/poll-messages", {"id": bot_poll})
            self.assertEqual(st, 200, b2)
            self.assertNotIn("outbox_sweep", b2)
            self.assertEqual([m["id"] for m in b2["messages"]], kept_poll[10:20])
            self.assertTrue(b2["has_more"])
            self.assertEqual(b2["remaining_count"], 5)
            self.assertEqual(b2["next_after_id"], kept_poll[19])

            # Batch 3 (final 5)
            st, b3 = h.req("POST", "/poll-messages", {"id": bot_poll})
            self.assertEqual(st, 200, b3)
            self.assertEqual([m["id"] for m in b3["messages"]], kept_poll[20:])
            self.assertFalse(b3["has_more"])
            self.assertEqual(b3["remaining_count"], 0)
            self.assertIsNone(b3["next_after_id"])

            # Heartbeat-first reconnect ALSO sweeps BEFORE going online
            st, hb = h.req("POST", "/heartbeat", {"id": bot_hb, "bridge_mode": "cloud"})
            self.assertEqual(st, 200, hb)
            self.assertTrue(hb["ok"])
            st, hb_p1 = h.req("POST", "/poll-messages", {"id": bot_hb})
            self.assertEqual(st, 200, hb_p1)
            self.assertEqual([m["id"] for m in hb_p1["messages"]], hb_fresh[-25:-15])
            self.assertTrue(hb_p1["has_more"])
            self.assertEqual(hb_p1["remaining_count"], 15)

            # Verify activity events recorded sweep counts & zero rows deleted
            with h.sql_conn() as conn:
                total = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
                self.assertEqual(total, 40 + 33)
                sweeps = conn.execute(
                    "SELECT payload_json FROM activity_events WHERE kind = 'bot_outbox_sweep' ORDER BY seq ASC",
                ).fetchall()
                self.assertGreaterEqual(len(sweeps), 2)
                payloads = [json.loads(r["payload_json"]) for r in sweeps]
                self.assertTrue(any(p["expired_count"] == 5 and p["compacted_count"] == 10 for p in payloads))
                self.assertTrue(any(p["expired_count"] == 3 and p["compacted_count"] == 5 for p in payloads))
        finally:
            h.close()

    def test_poll_default_limit_zero_opts_out_of_truncation(self) -> None:
        h = OutboxBrokerHarness(extra_env={
            "PEERS_BOT_OUTBOX_TTL_HOURS": "0",
            "PEERS_BOT_OUTBOX_MAX_PER_BOT": "0",
            "PEERS_POLL_DEFAULT_LIMIT": "0",
        })
        h.start()
        try:
            human_id = h.create_human("CEO")
            bot_id = h.register_peer("UnlimitedPollBot")["id"]
            now = datetime.now(timezone.utc)
            with h.sql_conn() as conn:
                cur = conn.cursor()
                for i in range(25):
                    cur.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, ?)",
                        (human_id, bot_id, f"msg {i}", _iso(now - timedelta(seconds=30 - i)), f"direct:{bot_id}"),
                    )
                conn.commit()
            st, poll = h.req("POST", "/poll-messages", {"id": bot_id})
            self.assertEqual(st, 200)
            self.assertEqual(len(poll["messages"]), 25)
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
                # 1 already delivered historical row, 1 stale bot row, 1 legacy orphan row
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES ('dashboard', 'legacy-bot', 'old delivered', ?, 1)",
                    (_iso(now - timedelta(days=3)),),
                )
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES ('dashboard', 'legacy-bot', 'stale bot pending', ?, 0)",
                    (_iso(now - timedelta(days=2)),),
                )
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES ('legacy-bot', 'dashboard', 'legacy orphan', ?, 0)",
                    (_iso(now - timedelta(days=2)),),
                )
                conn.commit()

            # Boot broker against legacy DB — startup migration adds delivery_state & sweeps stale bot row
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
                # Historical delivered row preserved untouched
                self.assertEqual(rows["old delivered"][0], 1)
                # Stale bot row auto-expired on startup
                self.assertEqual(rows["stale bot pending"], (1, "expired"))
                # Legacy orphan stays pending until operator dismisses
                self.assertEqual(rows["legacy orphan"][0], 0)

                # Operator dismisses orphan via API
                st, res = h.req("POST", "/api/queues/orphans/dismiss", {"confirm": True})
                self.assertEqual(st, 200, res)
                self.assertEqual(res["dismissed"], 1)
                with h.sql_conn() as conn:
                    st_row = conn.execute(
                        "SELECT delivered, delivery_state FROM messages WHERE text = 'legacy orphan'",
                    ).fetchone()
                    self.assertEqual((int(st_row[0]), st_row[1]), (1, "dismissed"))
            finally:
                h.close()


class OrphanDismissDashboardUiContractTests(unittest.TestCase):
    def test_orphan_dismiss_ui_wiring_and_gate_hygiene(self) -> None:
        js_07d = (REPO_ROOT / "web/dashboard/js/07d-exec-drilldown-queues.js").read_text(encoding="utf-8")
        js_07e = (REPO_ROOT / "web/dashboard/js/07e-exec-detail-workspace.js").read_text(encoding="utf-8")
        js_07f = (REPO_ROOT / "web/dashboard/js/07f-exec-detail-queues.js").read_text(encoding="utf-8")
        built_html = (REPO_ROOT / "dashboard.html").read_text(encoding="utf-8")

        # 1) Top bar '전체 정리' / 'Dismiss all' + per-row '정리' / 'Dismiss'
        self.assertIn("execOrphanDismissAllBtn", js_07f)
        self.assertIn("data-dismiss-all-orphans", js_07f)
        self.assertIn("execT('전체 정리', 'Dismiss all')", js_07f)
        self.assertIn("data-dismiss-orphan-id", js_07f)
        self.assertIn("execT('정리', 'Dismiss')", js_07f)

        # 2) Confirm modal wiring (zero 1-click mutation)
        self.assertIn("openExecConfirmModal('orphan_dismiss'", js_07f)
        self.assertIn("kind === 'orphan_dismiss'", js_07e)
        self.assertIn("execOrphanDismissConfirmBox", js_07e)
        self.assertIn("execOrphanDismissConfirmSubmit", js_07e)
        self.assertIn("executeExecOrphanDismiss()", js_07e)

        # 3) API call wiring in 07d
        self.assertIn("async function executeExecOrphanDismiss()", js_07d)
        self.assertIn("/api/queues/orphans/dismiss", js_07d)
        self.assertIn("confirm: true", js_07d)

        # 4) Built dashboard.html includes all new UI hooks
        for needle in (
            "execOrphanDismissAllBtn",
            "execOrphanDismissConfirmBox",
            "execOrphanDismissConfirmSubmit",
            "/api/queues/orphans/dismiss",
        ):
            self.assertIn(needle, built_html)

        # 5) UI Gate hygiene: <2,500 lines, trailing newline, zero innerHTML, zero em dash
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
