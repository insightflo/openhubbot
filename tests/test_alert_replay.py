from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.test_alerts_stream import SSEClient

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-alert-replay-secret-token"
COOKIE_SECRET = "super-secret-cookie-value-xyz"
CF_JWT_SECRET = "cf-access-secret-jwt-value-xyz"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate, timeout: float = 5.0, interval: float = 0.05, description: str = "condition") -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}")


class AlertReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self._streams: list[SSEClient] = []
        self._log_lines: list[str] = []
        self._log_lock = threading.Lock()
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
            }
        )
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        self._log_thread = threading.Thread(target=self._drain_logs, daemon=True)
        self._log_thread.start()
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.05)
        raise RuntimeError(f"Broker failed to start in time; logs={self.logs()}")

    def tearDown(self) -> None:
        for stream in self._streams:
            stream.close()
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
        if self.proc.stdout is not None:
            self.proc.stdout.close()
        self.tmp.cleanup()

    def _drain_logs(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            with self._log_lock:
                self._log_lines.append(line.rstrip("\r\n"))

    def logs(self) -> list[str]:
        with self._log_lock:
            return list(self._log_lines)

    def _req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        expected: int | None = None,
    ) -> tuple[int, dict]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                payload = json.loads(resp.read().decode("utf-8") or "{}")
                status = resp.status
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else {}
            except Exception:
                payload = {"raw": raw}
            status = err.code
        if expected is not None:
            self.assertEqual(status, expected, payload)
        return status, payload

    def _open_sse(self, path: str, extra_headers: dict[str, str] | None = None) -> SSEClient:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        if extra_headers:
            headers.update(extra_headers)
        client = SSEClient(f"{self.base}{path}", headers=headers)
        self._streams.append(client)
        return client

    def _create_human(self, alias: str = "CEO") -> str:
        _, payload = self._req("POST", "/api/peers", {"alias": alias, "role": "human"}, expected=201)
        return payload["id"]

    def _create_bot(self, alias: str = "OpsBot") -> str:
        _, payload = self._req("POST", "/api/peers", {"alias": alias, "role": "peer"}, expected=201)
        return payload["id"]

    def _snapshot(self) -> dict:
        _, payload = self._req("GET", "/api/snapshot", expected=200)
        return payload

    def _sqlite_exec(self, sql: str, params: tuple = ()) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def _sqlite_all(self, sql: str, params: tuple = ()) -> list[tuple]:
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def _last_msg_id(self) -> int:
        rows = self._sqlite_all("SELECT MAX(id) FROM messages")
        return int(rows[0][0] or 0)

    def _collect_until_quiet(self, stream: SSEClient, wait_s: float = 0.25) -> list[tuple[str, dict]]:
        events: list[tuple[str, dict]] = []
        while True:
            try:
                ev, payload, _ = stream.events.get(timeout=wait_s)
                events.append((ev, payload))
            except Exception:
                break
        return events

    def _fronted_id(self, source_id: int) -> int:
        """HubBot rings an incident another bot reported, in the message right after it."""
        _, listing = self._req("GET", "/api/messages?limit=200", expected=200)
        row = min((m for m in listing["messages"] if m["id"] > source_id), key=lambda m: m["id"])
        self.assertEqual((row["from_id"], row["room_id"]), ("hubbot", "direct:hubbot"))
        return int(row["id"])

    def test_incident_and_pending_approval_replay_without_subscribers(self) -> None:
        human_id = self._create_human()
        bot_id = self._create_bot("IncidentBot")

        # Confirm zero alert subscribers initially.
        snap0 = self._snapshot()
        self.assertIs(snap0["hub"]["alert_events"], True)
        self.assertEqual(snap0["hub"]["sse_alert_clients"], 0)
        self.assertEqual(snap0["hub"]["alert_message_ids"], [])

        # 1) Send two incidents while NO mode=alerts client is connected.
        _, inc1 = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": human_id, "text": "[장애] db-primary\nconnection refused"},
            expected=201,
        )
        inc1_id = self._fronted_id(int(inc1["id"]))
        _, inc2 = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": human_id, "text": "[장애] api-edge\n502 spike"},
            expected=201,
        )
        inc2_id = self._fronted_id(int(inc2["id"]))
        # 2) Create a pending approval card while NO mode=alerts client is connected.
        _, pending_res = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": bot_id,
                "target_human_id": human_id,
                "title": "Pending Deploy Approval",
                "summary": "Deploy v1.2",
            },
            expected=201,
        )
        pending_msg_id = int(pending_res["approval"]["relay_message_id"])

        # 3) Create a cancelled approval card and a decided (approved) approval card.
        _, cancelled_res = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": bot_id,
                "target_human_id": human_id,
                "title": "Cancelled Approval",
                "summary": "Never mind",
            },
            expected=201,
        )
        cancelled_msg_id = int(cancelled_res["approval"]["relay_message_id"])
        self._req(
            "POST",
            f"/api/approvals/{cancelled_res['approval']['id']}/cancel",
            {"decided_by": human_id, "reason": "stale"},
            expected=200,
        )
        _, decided_res = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": bot_id,
                "target_human_id": human_id,
                "title": "Decided Approval",
                "summary": "Already handled",
            },
            expected=201,
        )
        decided_msg_id = int(decided_res["approval"]["relay_message_id"])
        self._req(
            "POST",
            f"/api/approvals/{decided_res['approval']['id']}/decide",
            {"decision": "approved", "decided_by": human_id},
            expected=200,
        )

        # 4) Send a regular quieted proactive report in focus mode (MUST NOT log or replay).
        self._req("PATCH", f"/api/peers/{bot_id}", {"notify_mode": "focus"}, expected=200)
        _, quiet = self._req(
            "POST",
            "/send-message",
            {"from_id": bot_id, "to_id": human_id, "text": "정기 상태 요약입니다", "proactive": True},
            expected=200,
        )
        quiet_msg_id = int(quiet["message_id"])

        # 5) Send an incident that gets delivered=1 and another with unanswered_cleared_at set.
        _, inc_delivered = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": human_id, "text": "[장애] cache-node\nalready read"},
            expected=201,
        )
        inc_delivered_id = self._fronted_id(int(inc_delivered["id"]))
        self._req("POST", "/api/messages/read", {"ids": [inc_delivered_id]}, expected=200)

        _, inc_cleared = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": human_id, "text": "[장애] worker-pool\ncleared"},
            expected=201,
        )
        inc_cleared_id = self._fronted_id(int(inc_cleared["id"]))
        self._sqlite_exec(
            "UPDATE messages SET unanswered_cleared_at = ? WHERE id = ?",
            ("2026-12-25T12:00:00.000Z", inc_cleared_id),
        )

        # Verify hub_alert_dispatch_log and snapshot().hub.alert_message_ids exclude quieted report.
        expected_alert_ids = [
            inc1_id,
            inc2_id,
            pending_msg_id,
            cancelled_msg_id,
            decided_msg_id,
            inc_delivered_id,
            inc_cleared_id,
        ]
        snap1 = self._snapshot()
        alert_ids_snap = snap1["hub"]["alert_message_ids"]
        for mid in expected_alert_ids:
            self.assertIn(mid, alert_ids_snap)
        self.assertNotIn(quiet_msg_id, alert_ids_snap)

        logged_rows = self._sqlite_all("SELECT message_id FROM hub_alert_dispatch_log")
        logged_ids = {int(r[0]) for r in logged_rows}
        self.assertNotIn(quiet_msg_id, logged_ids)
        self.assertTrue(set(expected_alert_ids).issubset(logged_ids))

        # Reconnect mode=alerts: expect alert_init first, then ONLY inc1, inc2, pending_msg_id in ASC order.
        stream = self._open_sse("/api/stream?mode=alerts")
        ev0, init_payload, _ = stream.next_event()
        self.assertEqual(ev0, "alert_init")
        self.assertEqual(set(init_payload.keys()), {"peers", "latest_message_id", "review_task_ids"})

        replayed = self._collect_until_quiet(stream, wait_s=0.3)
        self.assertTrue(all(ev == "message" for ev, _ in replayed), replayed)
        replayed_ids = [int(payload["id"]) for _, payload in replayed]
        self.assertEqual(replayed_ids, sorted([inc1_id, inc2_id, pending_msg_id]))
        self.assertEqual(len(replayed_ids), len(set(replayed_ids)))

        # Verify sse_alert_clients 0 -> 1 -> 0.
        self.assertEqual(self._snapshot()["hub"]["sse_alert_clients"], 1)
        stream.close()
        _wait_for(
            lambda: self._snapshot()["hub"]["sse_alert_clients"] == 0,
            timeout=3.0,
            description="sse_alert_clients back to 0",
        )

    def test_replay_cap_20_ttl_12h_and_snapshot_cap_50_prune_48h(self) -> None:
        human_id = self._create_human()
        bot_id = self._create_bot("CapBot")

        now_ms = int(time.time() * 1000)
        old_13h_ms = now_ms - (13 * 3600_000)
        old_49h_ms = now_ms - (49 * 3600_000)

        # Insert 2 old messages (13h old, 49h old) directly into messages + dispatch log.
        def _insert_raw_msg(text: str, dispatched_ms: int) -> int:
            conn = sqlite3.connect(self.db_path)
            try:
                cur = conn.execute(
                    """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                       VALUES (?, ?, ?, ?, 0, 'CapBot', 'peer', ?)""",
                    (bot_id, human_id, text, "2026-12-24T00:00:00.000Z", f"direct:{bot_id}"),
                )
                mid = int(cur.lastrowid)
                conn.execute(
                    "INSERT INTO hub_alert_dispatch_log (message_id, dispatched_at_ms, kind) VALUES (?, ?, 'incident_open')",
                    (mid, dispatched_ms),
                )
                conn.commit()
                return mid
            finally:
                conn.close()

        stale_13h_id = _insert_raw_msg("[장애] stale-13h", old_13h_ms)
        stale_49h_id = _insert_raw_msg("[장애] stale-49h", old_49h_ms)

        # Insert 55 recent alert messages (all within 12h, all undelivered).
        recent_ids: list[int] = []
        conn = sqlite3.connect(self.db_path)
        try:
            for i in range(55):
                cur = conn.execute(
                    """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                       VALUES (?, ?, ?, ?, 0, 'CapBot', 'peer', ?)""",
                    (bot_id, human_id, f"[장애] burst-{i}", "2026-12-25T12:00:00.000Z", f"direct:{bot_id}"),
                )
                mid = int(cur.lastrowid)
                recent_ids.append(mid)
                conn.execute(
                    "INSERT INTO hub_alert_dispatch_log (message_id, dispatched_at_ms, kind) VALUES (?, ?, 'incident_open')",
                    (mid, now_ms - (55 - i) * 1000),
                )
            conn.commit()
        finally:
            conn.close()

        # snapshot().hub.alert_message_ids must exclude 13h/49h and cap at newest 50.
        snap = self._snapshot()
        snap_ids = snap["hub"]["alert_message_ids"]
        self.assertEqual(len(snap_ids), 50)
        self.assertEqual(snap_ids, recent_ids[-50:])
        self.assertNotIn(stale_13h_id, snap_ids)
        self.assertNotIn(stale_49h_id, snap_ids)

        # mode=alerts replay must keep the newest 20 rows in ASC order and exclude 13h/49h.
        stream = self._open_sse("/api/stream?mode=alerts")
        ev0, _, _ = stream.next_event()
        self.assertEqual(ev0, "alert_init")
        replayed = self._collect_until_quiet(stream, wait_s=0.35)
        replayed_ids = [int(payload["id"]) for ev, payload in replayed if ev == "message"]
        self.assertEqual(len(replayed_ids), 20)
        self.assertEqual(replayed_ids, recent_ids[-20:])
        self.assertNotIn(stale_13h_id, replayed_ids)
        self.assertNotIn(stale_49h_id, replayed_ids)

        # 49h row must have been pruned opportunistically on replay.
        remaining_ids = {int(r[0]) for r in self._sqlite_all("SELECT message_id FROM hub_alert_dispatch_log")}
        self.assertNotIn(stale_49h_id, remaining_ids)

    def test_foreground_legacy_and_delta_emit_alert_after_message(self) -> None:
        human_id = self._create_human()
        bot_id = self._create_bot("FocusBot")
        self._req("PATCH", f"/api/peers/{bot_id}", {"notify_mode": "focus"}, expected=200)

        legacy = self._open_sse("/api/stream")
        ev, snap_payload, _ = legacy.next_event()
        self.assertEqual(ev, "snapshot")
        base_seq = int(snap_payload["event_seq"])
        base_epoch = str(snap_payload["stream_epoch"])

        delta = self._open_sse(f"/api/stream?mode=delta&since={base_seq}&epoch={base_epoch}")

        def _next_pair(stream: SSEClient, want_msg_id: int) -> tuple[dict, dict]:
            seen_msg = None
            deadline = time.time() + 4.0
            while time.time() < deadline:
                ev_name, payload, _ = stream.next_event(timeout=max(0.2, deadline - time.time()))
                if ev_name == "message" and int(payload.get("id", -1)) == want_msg_id:
                    seen_msg = payload
                elif ev_name == "alert" and int(payload.get("message_id", -1)) == want_msg_id:
                    self.assertIsNotNone(seen_msg, "event: alert arrived BEFORE event: message")
                    self.assertEqual(set(payload.keys()), {"message_id", "room_id"})
                    return seen_msg, payload
            raise AssertionError(f"Did not observe message+alert for {want_msg_id}")

        # 1) [장애] emits message then alert on BOTH legacy and delta streams.
        _, inc = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": human_id, "text": "[장애] billing-api\ntimeout"},
            expected=201,
        )
        inc_id = self._fronted_id(int(inc["id"]))
        _, legacy_alert = _next_pair(legacy, inc_id)
        _, delta_alert = _next_pair(delta, inc_id)
        self.assertEqual(legacy_alert, {"message_id": inc_id, "room_id": "direct:hubbot"})
        self.assertEqual(delta_alert, {"message_id": inc_id, "room_id": "direct:hubbot"})

        # 2) Pending approval card emits message then alert on BOTH legacy and delta streams.
        _, app_res = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": bot_id,
                "target_human_id": human_id,
                "title": "Approve Migration",
                "summary": "Run schema step",
            },
            expected=201,
        )
        app_msg_id = int(app_res["approval"]["relay_message_id"])
        _, legacy_app_alert = _next_pair(legacy, app_msg_id)
        _, delta_app_alert = _next_pair(delta, app_msg_id)
        self.assertEqual(legacy_app_alert["message_id"], app_msg_id)
        self.assertEqual(delta_app_alert["message_id"], app_msg_id)

        # 3) Quieted regular proactive report in focus mode MUST NOT emit event: alert.
        _, quiet = self._req(
            "POST",
            "/send-message",
            {"from_id": bot_id, "to_id": human_id, "text": "조용한 정기 보고", "proactive": True},
            expected=200,
        )
        quiet_id = int(quiet["message_id"])
        for label, stream in (("legacy", legacy), ("delta", delta)):
            events = self._collect_until_quiet(stream, wait_s=0.35)
            alert_hits = [
                payload for ev_name, payload in events
                if ev_name == "alert" and int(payload.get("message_id", -1)) == quiet_id
            ]
            self.assertEqual(alert_hits, [], f"{label} unexpectedly emitted alert for quieted report")

    def test_connect_and_close_logs_sanitize_ua_and_hide_secrets(self) -> None:
        # Test control chars (TAB/BEL/DEL), quotes, and >120 char truncation over HTTP.
        # (CR/LF is rejected by HTTP parsers before reaching handlers, so we also assert
        # our regex strips CR/LF/NULL/quotes in the broker source.)
        dirty_ua = 'OpenHubBot/0.9\t"quoted"\t' + ("X" * 160)
        stream = self._open_sse(
            "/api/stream?mode=alerts",
            extra_headers={
                "User-Agent": dirty_ua,
                "Cookie": f"ohb_sse={COOKIE_SECRET}",
                "CF-Access-Jwt-Assertion": CF_JWT_SECRET,
            },
        )
        ev, _, _ = stream.next_event()
        self.assertEqual(ev, "alert_init")
        time.sleep(0.15)
        stream.close()

        _wait_for(
            lambda: any("[alerts-stream] close " in line for line in self.logs()),
            timeout=3.0,
            description="alerts-stream close log line",
        )
        alert_logs = [line for line in self.logs() if "[alerts-stream]" in line]
        open_lines = [line for line in alert_logs if "[alerts-stream] open " in line]
        close_lines = [line for line in alert_logs if "[alerts-stream] close " in line]
        self.assertEqual(len(open_lines), 1, alert_logs)
        self.assertEqual(len(close_lines), 1, alert_logs)

        open_line = open_lines[0]
        close_line = close_lines[0]
        self.assertRegex(open_line, r'^\[alerts-stream\] open ua="[^"]+" clients=1$')
        self.assertRegex(close_line, r'^\[alerts-stream\] close ua="[^"]+" duration_s=\d+\.\d+ clients=0$')

        m_ua = re.search(r'ua="([^"]+)"', open_line)
        self.assertIsNotNone(m_ua)
        logged_ua = m_ua.group(1)
        self.assertLessEqual(len(logged_ua), 120)
        self.assertNotIn("\r", logged_ua)
        self.assertNotIn("\n", logged_ua)
        self.assertNotIn("\t", logged_ua)
        self.assertNotIn("\x07", logged_ua)
        self.assertNotIn("\x7f", logged_ua)
        self.assertNotIn('"', logged_ua)
        self.assertIn("OpenHubBot/0.9", logged_ua)

        all_log_text = "\n".join(self.logs())
        self.assertNotIn("Bearer", all_log_text)
        self.assertNotIn(TOKEN, all_log_text)
        self.assertNotIn(COOKIE_SECRET, all_log_text)
        self.assertNotIn(CF_JWT_SECRET, all_log_text)


if __name__ == "__main__":
    unittest.main()
