"""End-to-end evidence for Huly A4/A11/A12.

The tests in this file intentionally run against the real Bun broker and real
Chrome. They cover the ordered delta SSE protocol, atomic optimistic row
versions/migrations, reachable time-blocking gestures, and workspace routes.
"""

from __future__ import annotations

import json
import os
import platform
import queue
import re
import shutil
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
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
TOKEN = "test-workspace-routes-sse-token"
T1 = "2027-01-15T06:00:00Z"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate: Callable[[], Any], timeout: float = 10.0, interval: float = 0.05, description: str = "condition"):
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001 - intentional retry loop
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}: {last_error}")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _iso_in(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class SSEClient:
    """Threaded SSE reader which preserves event ids and comments."""

    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        req = urllib.request.Request(url, headers=headers or {})
        self.resp = urllib.request.urlopen(req, timeout=8.0)
        self.items: queue.Queue[dict[str, Any]] = queue.Queue()
        self._closed = False
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        event_name = ""
        event_id: str | None = None
        data_lines: list[str] = []
        comments: list[str] = []
        try:
            while not self._closed:
                raw = self.resp.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    if comments and not event_name and not data_lines and event_id is None:
                        self.items.put({"type": "comment", "comment": "\n".join(comments), "raw_event": "comment"})
                    elif event_name or data_lines or event_id is not None:
                        raw_data = "\n".join(data_lines)
                        try:
                            payload = json.loads(raw_data) if raw_data else {}
                        except json.JSONDecodeError:
                            payload = {"raw": raw_data}
                        self.items.put({
                            "type": "event",
                            "event": event_name or "message",
                            "id": event_id,
                            "data": payload,
                            "raw_data": raw_data,
                        })
                    event_name = ""
                    event_id = None
                    data_lines = []
                    comments = []
                    continue
                if line.startswith(":"):
                    comments.append(line[1:].lstrip())
                elif line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("id:"):
                    event_id = line[3:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
        except Exception:
            pass

    def next_item(self, timeout: float = 4.0) -> dict[str, Any]:
        return self.items.get(timeout=timeout)

    def next_event(self, timeout: float = 4.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        while True:
            item = self.next_item(timeout=max(0.05, deadline - time.time()))
            if item["type"] == "event":
                return item
            if time.time() >= deadline:
                raise queue.Empty()

    def drain(self, quiet_seconds: float = 0.15, max_seconds: float = 2.0) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        deadline = time.time() + max_seconds
        while time.time() < deadline:
            try:
                out.append(self.next_item(timeout=quiet_seconds))
            except queue.Empty:
                break
        return out

    def close(self) -> None:
        self._closed = True
        try:
            self.resp.close()
        except Exception:
            pass


def wait_sse(stream: SSEClient, predicate: Callable[[dict[str, Any]], bool], description: str, timeout: float = 6.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    last: dict[str, Any] | None = None
    while time.time() < deadline:
        try:
            item = stream.next_item(timeout=max(0.05, deadline - time.time()))
            last = item
            if item["type"] == "event" and predicate(item):
                return item
        except queue.Empty:
            break
    raise AssertionError(f"timed out waiting for {description}; last={last!r}")


class BrokerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.streams: list[SSEClient] = []
        self.broker: subprocess.Popen[bytes] | None = None
        self._start_broker()

    def tearDown(self) -> None:
        for stream in self.streams:
            stream.close()
        self._stop_broker()
        self.tmp.cleanup()

    def _broker_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env.update({
            "CLAUDE_PEERS_PORT": str(self.port),
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_DB": str(self.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
            "PEERS_UNANSWERED_THRESHOLD_MS": "1",
            "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
            "HUBBOT_ROUTINE_INTERVAL_MS": "0",
            "PEERS_SCHEDULE_WAKEUP_INTERVAL_MS": "0",
        })
        for key in (
            "HUBBOT_PROVIDER", "HUBBOT_AUTH_TYPE", "HUBBOT_MODEL", "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY", "HUBBOT_RUNTIME", "HUBBOT_RUST_URL", "HUBBOT_RUST_TIMEOUT_MS",
        ):
            env.pop(key, None)
        return env

    def _start_broker(self) -> None:
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=self._broker_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(self._health_ok, timeout=10.0, description="broker health")
        except Exception:
            self._stop_broker()
            raise

    def _stop_broker(self) -> None:
        if self.broker is not None and self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait(timeout=2)
        self.broker = None

    def restart_broker(self) -> None:
        self._stop_broker()
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                self._start_broker()
                return
            except Exception:
                time.sleep(0.1)
        self._start_broker()

    def _health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = TOKEN,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        all_headers: dict[str, str] = dict(headers or {})
        if token is not None:
            all_headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            all_headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=all_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            exc.close()
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, payload

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def create_peer(self, alias: str, role: str = "bot", **extra: Any) -> str:
        status, payload = self.request(
            "POST", "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer", **extra},
        )
        self.assertEqual(status, 201, payload)
        peer_id = str(payload["id"])
        if role != "human":
            self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def create_task(self, title: str, **overrides: Any) -> dict[str, Any]:
        body = {"title": title, "description": overrides.pop("description", ""), "dispatch": False, **overrides}
        status, payload = self.request("POST", "/api/tasks", body)
        self.assertEqual(status, 201, payload)
        return payload["task"]

    def schedule_body(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "ops",
            "title": "schedule evidence",
            "why": "route and synchronization evidence",
            "details": "",
            "scheduled_at": T1,
            "duration_min": 60,
        }
        body.update(overrides)
        return body

    def create_schedule(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        status, payload = self.request("POST", "/api/schedules", self.schedule_body(bot_id, **overrides))
        self.assertEqual(status, 201, payload)
        return payload["schedule"]

    def get_schedule(self, schedule_id: int) -> dict[str, Any]:
        status, payload = self.request("GET", f"/api/schedules/{schedule_id}")
        self.assertEqual(status, 200, payload)
        return payload["schedule"]

    def patch_schedule(self, schedule_id: int, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self.request("PATCH", f"/api/schedules/{schedule_id}", body)

    def send_message(self, to_id: str, text: str, **overrides: Any) -> dict[str, Any]:
        body = {"to_id": to_id, "text": text, "auto_task": False, **overrides}
        status, payload = self.request("POST", "/api/messages", body)
        self.assertEqual(status, 201, payload)
        return payload

    def snapshot(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200, payload)
        return payload

    def settle_delta_publication(self, delay: float = 0.2, timeout: float = 5.0) -> dict[str, Any]:
        """Return a snapshot once delta publication has gone quiet.

        The broker coalesces snapshot publications into one trailing flush up to
        CLAUDE_PEERS_SNAPSHOT_COALESCE_MS (150 ms) after the last mutation. A
        fixed sleep shorter than that window let the flush land after the
        "settled" read, so a later assertion saw one extra reset marker. Wait
        for two reads, one coalesce window apart, that agree on event_seq.
        """
        deadline = time.monotonic() + timeout
        time.sleep(delay)
        current = self.snapshot()
        while time.monotonic() < deadline:
            time.sleep(delay)
            following = self.snapshot()
            if (
                following["event_seq"] == current["event_seq"]
                and following["stream_epoch"] == current["stream_epoch"]
            ):
                return following
            current = following
        return current

    def canonical_snapshot(self, data: dict[str, Any]) -> dict[str, Any]:
        canonical = json.loads(json.dumps(data))
        canonical.pop("ts", None)
        return canonical

    def assert_authoritative_snapshot_matches_fresh(self, data: dict[str, Any], description: str) -> None:
        fresh = self.snapshot()
        self.assertEqual(
            self.canonical_snapshot(data),
            self.canonical_snapshot(fresh),
            f"{description}: authoritative SSE snapshot must equal fresh /api/snapshot",
        )

    def open_sse(self, suffix: str = "", headers: dict[str, str] | None = None) -> SSEClient:
        sep = "&" if suffix.startswith("?") else "?"
        url = f"{self.base}/api/stream{suffix}{sep}token={urllib.parse.quote(TOKEN)}" if suffix else f"{self.base}/api/stream?token={urllib.parse.quote(TOKEN)}"
        stream = SSEClient(url, headers=headers)
        self.streams.append(stream)
        return stream

    def open_delta(self, cursor: Any = None, epoch: str | None = None, *, header_cursor: Any = None, raw_cursor: str | None = None) -> SSEClient:
        params: dict[str, str] = {"mode": "delta"}
        if raw_cursor is not None:
            params["last_event_id"] = raw_cursor
        elif cursor is not None:
            params["last_event_id"] = str(cursor)
        if epoch is not None:
            params["epoch"] = epoch
        headers = {"Last-Event-ID": str(header_cursor)} if header_cursor is not None else None
        return self.open_sse("?" + urllib.parse.urlencode(params), headers=headers)


class DeltaStreamEvidenceTests(BrokerTestCase):
    def test_concurrent_readers_legacy_isolation_zero_reader_ring_and_handoff(self) -> None:
        bot = self.create_peer("DeltaBot")
        legacy = self.open_sse()
        delta = self.open_delta()
        alerts = self.open_sse("?mode=alerts")

        legacy_initial = wait_sse(legacy, lambda item: item["event"] == "snapshot", "legacy initial snapshot")
        delta_initial = wait_sse(delta, lambda item: item["event"] == "snapshot", "delta initial snapshot")
        alert_initial = wait_sse(alerts, lambda item: item["event"] == "alert_init", "alerts init")
        self.assertIsNone(legacy_initial["id"], "legacy SSE frames must not gain delta-only id fields")
        self.assertIsNotNone(delta_initial["id"])
        epoch = delta_initial["data"]["stream_epoch"]
        base_seq = int(delta_initial["data"]["event_seq"])
        self.assertEqual(int(delta_initial["id"]), base_seq)
        self.assertNotIn("stream_epoch", alert_initial["data"])

        created = self.send_message(bot, "interleaved create/delete evidence")
        status, deleted = self.request("DELETE", f"/api/messages/{created['id']}")
        self.assertEqual(status, 200, deleted)

        msg_item = wait_sse(delta, lambda item: item["event"] == "message" and item["data"].get("id") == created["id"], "delta live message")
        del_item = wait_sse(delta, lambda item: item["event"] == "message_deleted" and item["data"].get("id") == created["id"], "delta live delete")
        snapshot_item = wait_sse(
            delta,
            lambda item: item["event"] == "snapshot" and int(item["id"] or 0) > int(del_item["id"]),
            "delta coalesced authoritative snapshot",
        )
        self.assertLess(int(msg_item["id"]), int(del_item["id"]))
        self.assertLess(int(del_item["id"]), int(snapshot_item["id"]))
        self.assertEqual(msg_item["data"]["stream_epoch"], epoch)
        self.assertEqual(del_item["data"]["stream_epoch"], epoch)
        self.assertNotIn("replayed", msg_item["data"])
        self.assertIn("stats", snapshot_item["data"])
        self.assertIn("schedules_summary", snapshot_item["data"])
        self.assert_authoritative_snapshot_matches_fresh(snapshot_item["data"], "live delta snapshot")

        legacy_items = legacy.drain(quiet_seconds=0.25, max_seconds=1.5)
        self.assertTrue(any(item.get("event") == "message" for item in legacy_items), legacy_items)
        self.assertTrue(any(item.get("event") == "message_deleted" for item in legacy_items), legacy_items)
        self.assertTrue(all(item.get("id") is None for item in legacy_items if item["type"] == "event"), "legacy byte-compatible frames must not include id:")
        alert_items = alerts.drain(quiet_seconds=0.2, max_seconds=0.8)
        self.assertFalse(any(item.get("event") in {"message", "message_deleted", "snapshot", "reset"} for item in alert_items), alert_items)

        delta.drain()
        before_close = self.settle_delta_publication()
        high_before_close = int(before_close["event_seq"])
        delta.close()
        self.send_message(bot, "zero reader ring first")
        self.send_message(bot, "zero reader ring second")
        after_close = self.settle_delta_publication()
        high_after_close = int(after_close["event_seq"])
        replay = self.open_delta(high_before_close, epoch)
        first = wait_sse(replay, lambda item: item["event"] == "snapshot", "zero-reader reset-crossing snapshot")
        self.assertEqual(int(first["id"]), high_after_close)
        self.assertEqual(first["data"]["event_seq"], high_after_close)
        self.assert_authoritative_snapshot_matches_fresh(first["data"], "zero-reader replay")

        # Opening exactly at H is the mutation-during-handoff boundary: the
        # server may emit only a comment, then live mutation frames must continue at H+1.
        handoff_high = int(self.settle_delta_publication()["event_seq"])
        handoff = self.open_delta(handoff_high, epoch)
        handoff_first = handoff.next_item(timeout=2)
        self.assertEqual(handoff_first["type"], "comment", handoff_first)
        sent = self.send_message(bot, "mutation during handoff")
        handoff_msg = wait_sse(handoff, lambda item: item["event"] == "message" and item["data"].get("id") == sent["id"], "handoff mutation")
        self.assertEqual(int(handoff_msg["id"]), handoff_high + 1)

        # Repeated disconnect/reconnect at the current high watermark yields
        # opening comments only (no duplicate replay loop).
        for _ in range(3):
            high = int(self.settle_delta_publication()["event_seq"])
            stream = self.open_delta(high, epoch)
            item = stream.next_item(timeout=2)
            self.assertEqual(item["type"], "comment", item)
            self.assertEqual([], stream.drain(quiet_seconds=0.2, max_seconds=0.5))
            stream.close()

    def test_cursor_boundaries_eviction_header_precedence_invalid_and_epoch_restart(self) -> None:
        bot = self.create_peer("CursorBot")
        sched = self.create_schedule(bot, title="cursor byte eviction pump")
        baseline = self.settle_delta_publication()
        baseline_high = int(baseline["event_seq"])
        # Large schedule rows exercise the byte-budget eviction path with far
        # fewer requests than filling the 500-count cap one small row at a time.
        # Snapshot itself contains only schedules_summary, so these frames stay
        # ring-sized without making every authoritative snapshot huge.
        large_details = "cursor-byte-eviction-" + ("x" * 150_000)
        for idx in range(30):
            status, payload = self.patch_schedule(sched["id"], {"details": large_details + str(idx), "updated_by": "cursor-test"})
            self.assertEqual(status, 200, payload)
        snap = self.settle_delta_publication()
        epoch = snap["stream_epoch"]
        high = int(snap["event_seq"])
        ring_records = int(snap["hub"]["delta_replay_ring_records"])
        ring_bytes = int(snap["hub"]["delta_replay_ring_bytes"])
        self.assertLessEqual(ring_records, 500)
        self.assertLessEqual(ring_bytes, 4 * 1024 * 1024)
        self.assertLess(ring_records, high - baseline_high + 1, "large frames must evict older ring records")
        oldest = high - ring_records + 1

        # Once the retained slice contains a reset marker, row-level replay is no
        # longer authoritative. The protocol therefore collapses it into exactly
        # one fresh snapshot at H rather than replaying partial pre-reset rows.
        retained = self.open_delta(oldest - 1, epoch)
        retained_reset = wait_sse(retained, lambda item: item["event"] == "snapshot", "reset-crossing retained-cursor snapshot")
        self.assertEqual(int(retained_reset["id"]), high)
        self.assertEqual(retained_reset["data"]["event_seq"], high)
        self.assertEqual(retained_reset["data"]["stream_epoch"], epoch)
        self.assert_authoritative_snapshot_matches_fresh(retained_reset["data"], "retained-cursor reset crossing")
        retained.close()

        evicted = self.open_delta(oldest - 2, epoch)
        reset = wait_sse(evicted, lambda item: item["event"] == "snapshot", "evicted cursor reset")
        self.assertEqual(int(reset["id"]), high)
        self.assertEqual(reset["data"]["event_seq"], high)
        self.assertEqual(reset["data"]["stream_epoch"], epoch)
        evicted.close()

        future = self.open_delta(high + 1, epoch)
        future_reset = wait_sse(future, lambda item: item["event"] == "snapshot", "future cursor reset")
        self.assertEqual(int(future_reset["id"]), high)
        future.close()

        wrong_epoch = self.open_delta(high, "definitely-wrong-epoch")
        wrong_epoch_reset = wait_sse(wrong_epoch, lambda item: item["event"] == "snapshot", "wrong epoch reset")
        self.assertEqual(int(wrong_epoch_reset["id"]), high)
        wrong_epoch.close()

        for invalid in ("abc", "-1", "1.5", "+1"):
            stream = self.open_delta(raw_cursor=invalid, epoch=epoch)
            item = wait_sse(stream, lambda row: row["event"] == "snapshot", f"invalid cursor {invalid} reset")
            self.assertEqual(int(item["id"]), high)
            stream.close()

        # Create one more mutation, then prove Last-Event-ID wins over a stale
        # query cursor: header=H means opening comment, not replay from H-1.
        stale = int(self.snapshot()["event_seq"])
        status, payload = self.patch_schedule(sched["id"], {"details": "small cursor header precedence", "updated_by": "cursor-test"})
        self.assertEqual(status, 200, payload)
        newest = int(self.settle_delta_publication()["event_seq"])
        header_stream = self.open_delta(stale, epoch, header_cursor=newest)
        first = header_stream.next_item(timeout=2)
        self.assertEqual(first["type"], "comment", first)
        self.assertEqual([], header_stream.drain(quiet_seconds=0.2, max_seconds=0.5))
        header_stream.close()

        old_epoch = epoch
        self.restart_broker()
        restarted_snapshot = self.snapshot()
        self.assertNotEqual(restarted_snapshot["stream_epoch"], old_epoch)
        self.assertEqual(int(restarted_snapshot["event_seq"]), 0)
        restarted = self.open_delta(high, old_epoch)
        restart_reset = wait_sse(restarted, lambda item: item["event"] == "snapshot", "restart epoch reset")
        self.assertEqual(restart_reset["data"]["stream_epoch"], restarted_snapshot["stream_epoch"])
        self.assertEqual(int(restart_reset["data"]["event_seq"]), 0)
        restarted.close()

    def test_message_delete_backfill_live_and_replayed_delta_equal_fresh_snapshot(self) -> None:
        bot = self.create_peer("BackfillBot")
        now = datetime.now(timezone.utc)
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            for idx in range(100):
                sent = (now - timedelta(minutes=200 - idx)).isoformat().replace("+00:00", "Z")
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES (?, ?, ?, ?, 0)",
                    (bot, bot, f"backfill seed {idx + 1}", sent),
                )
            conn.commit()
        finally:
            conn.close()

        opening = self.snapshot()
        opening_high = int(opening["event_seq"])
        epoch = opening["stream_epoch"]
        live = self.open_delta(opening_high, epoch)
        first = live.next_item(timeout=2)
        self.assertEqual(first["type"], "comment", first)

        created = self.send_message(bot, "101st live message")
        status, delete_payload = self.request("DELETE", f"/api/messages/{created['id']}")
        self.assertEqual(status, 200, delete_payload)
        delete_item = wait_sse(live, lambda item: item["event"] == "message_deleted" and item["data"].get("id") == created["id"], "live delete")
        live_snapshot = wait_sse(
            live,
            lambda item: item["event"] == "snapshot" and int(item["id"] or 0) > int(delete_item["id"]),
            "live backfill authoritative snapshot",
        )
        fresh = self.snapshot()

        self.assertEqual([row["id"] for row in live_snapshot["data"]["recent_messages"]], [row["id"] for row in fresh["recent_messages"]])
        self.assertEqual(len(fresh["recent_messages"]), 100)
        self.assertNotIn(created["id"], [row["id"] for row in fresh["recent_messages"]])
        self.assertEqual(live_snapshot["data"]["stats"]["messages_total"], fresh["stats"]["messages_total"])
        self.assertEqual(live_snapshot["data"]["stats"]["messages_undelivered"], fresh["stats"]["messages_undelivered"])
        self.assertEqual(live_snapshot["data"]["schedules_summary"], fresh["schedules_summary"])
        self.assert_authoritative_snapshot_matches_fresh(live_snapshot["data"], "live delete backfill")

        replay = self.open_delta(opening_high, epoch)
        replay_snapshot = wait_sse(replay, lambda item: item["event"] == "snapshot", "replayed backfill authoritative snapshot")
        self.assertEqual([row["id"] for row in replay_snapshot["data"]["recent_messages"]], [row["id"] for row in fresh["recent_messages"]])
        self.assertEqual(replay_snapshot["data"]["stats"]["messages_total"], fresh["stats"]["messages_total"])
        self.assertEqual(replay_snapshot["data"]["stats"]["messages_undelivered"], fresh["stats"]["messages_undelivered"])
        self.assertEqual(replay_snapshot["data"]["schedules_summary"], fresh["schedules_summary"])
        self.assert_authoritative_snapshot_matches_fresh(replay_snapshot["data"], "replayed delete backfill")

    def test_mutation_echo_before_and_after_http_response(self) -> None:
        bot = self.create_peer("EchoBot")
        snap = self.snapshot()
        stream = self.open_delta(int(snap["event_seq"]), snap["stream_epoch"])
        self.assertEqual(stream.next_item(timeout=2)["type"], "comment")
        mutation_id = "echo-create-123"
        body = self.schedule_body(bot, title="echo schedule", create_only=True, mutation_id=mutation_id)
        status, payload = self.request("POST", "/api/schedules", body)
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["mutation_id"], mutation_id)
        event = wait_sse(stream, lambda item: item["event"] == "schedule" and item["data"].get("mutation_id") == mutation_id, "create mutation echo")
        self.assertEqual(event["data"]["schedule"]["id"], payload["schedule"]["id"])
        patch_id = "echo-patch-456"
        status, patched = self.patch_schedule(payload["schedule"]["id"], {
            "duration_min": 75,
            "expected_version": payload["schedule"]["version"],
            "mutation_id": patch_id,
        })
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["mutation_id"], patch_id)
        patch_event = wait_sse(stream, lambda item: item["event"] == "schedule" and item["data"].get("mutation_id") == patch_id, "patch mutation echo")
        self.assertEqual(patch_event["data"]["schedule"]["version"], patched["schedule"]["version"])

    def test_zero_client_burst_keepalives_payload_free_ring_and_authoritative_reconnect(self) -> None:
        bot = self.create_peer("ZeroClientBot")
        task = self.create_task("zero client burst task", assignees=[bot])
        now = datetime.now(timezone.utc)
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            for idx in range(100):
                sent = (now - timedelta(minutes=150 - idx)).isoformat().replace("+00:00", "Z")
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered) VALUES (?, ?, ?, ?, 0)",
                    (bot, bot, f"zero-client snapshot weight {idx + 1}", sent),
                )
            conn.commit()
        finally:
            conn.close()

        baseline = self.settle_delta_publication()
        seq0 = int(baseline["event_seq"])
        epoch = baseline["stream_epoch"]
        records0 = int(baseline["hub"]["delta_replay_ring_records"])
        bytes0 = int(baseline["hub"]["delta_replay_ring_bytes"])

        latencies: list[float] = []
        started = time.monotonic()
        for idx in range(30):
            one_started = time.monotonic()
            status, payload = self.request("PATCH", f"/api/tasks/{task['id']}", {"description": f"zero-client burst {idx}"})
            latencies.append(time.monotonic() - one_started)
            self.assertEqual(status, 200, payload)
        elapsed = time.monotonic() - started
        after_burst = self.settle_delta_publication()
        records_after = int(after_burst["hub"]["delta_replay_ring_records"])
        bytes_after = int(after_burst["hub"]["delta_replay_ring_bytes"])
        snapshot_wire_bytes = len(json.dumps(after_burst, separators=(",", ":")).encode("utf-8"))
        record_growth = records_after - records0
        byte_growth = bytes_after - bytes0
        median_latency = sorted(latencies)[len(latencies) // 2]

        self.assertLess(elapsed, 5.0, f"zero-client burst too slow: {elapsed:.3f}s")
        self.assertLess(median_latency, 0.25, f"zero-client PATCH latency too high: {median_latency:.3f}s")
        self.assertLessEqual(record_growth, 62, "30 task deltas plus coalesced reset markers should stay small")
        self.assertLess(byte_growth, snapshot_wire_bytes, "ring growth must be tiny row records/reset markers, not repeated full snapshots")
        self.assertLessEqual(bytes_after, 4 * 1024 * 1024)

        heartbeat_before = self.settle_delta_publication()
        for _ in range(8):
            status, heartbeat = self.request("POST", "/heartbeat", {"id": bot})
            self.assertEqual(status, 200, heartbeat)
        heartbeat_after = self.settle_delta_publication()
        self.assertEqual(int(heartbeat_after["event_seq"]), int(heartbeat_before["event_seq"]), "pure keepalive heartbeats must not publish reset markers")
        self.assertEqual(int(heartbeat_after["hub"]["delta_replay_ring_records"]), int(heartbeat_before["hub"]["delta_replay_ring_records"]))
        self.assertEqual(int(heartbeat_after["hub"]["delta_replay_ring_bytes"]), int(heartbeat_before["hub"]["delta_replay_ring_bytes"]))

        replay = self.open_delta(seq0, epoch)
        authoritative = wait_sse(replay, lambda item: item["event"] == "snapshot", "zero-client authoritative reconnect snapshot")
        self.assertEqual(int(authoritative["id"]), int(heartbeat_after["event_seq"]))
        self.assertEqual(authoritative["data"]["event_seq"], int(heartbeat_after["event_seq"]))
        self.assertEqual(authoritative["data"]["stream_epoch"], epoch)
        self.assert_authoritative_snapshot_matches_fresh(authoritative["data"], "zero-client reconnect")
        replay.close()

    def test_invalid_mutation_id_rejected_before_db_writes(self) -> None:
        bot = self.create_peer("MutationValidationBot")
        task = self.create_task("mutation validation task", assignees=[bot])
        schedule = self.create_schedule(bot, title="mutation validation schedule")
        invalid_values = [123, "x" * 129]

        for invalid in invalid_values:
            before_task = self.sqlite_all("SELECT title, version, updated_at FROM tasks WHERE id = ?", (task["id"],))[0]
            status, payload = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": "must not write", "mutation_id": invalid})
            self.assertEqual(status, 400, payload)
            self.assertIn("mutation_id", json.dumps(payload))
            after_task = self.sqlite_all("SELECT title, version, updated_at FROM tasks WHERE id = ?", (task["id"],))[0]
            self.assertEqual(after_task, before_task)

            post_title = f"must not create {type(invalid).__name__} {len(str(invalid))}"
            before_count = int(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE title = ?", (post_title,))[0][0])
            post_body = self.schedule_body(bot, title=post_title, create_only=True, mutation_id=invalid)
            status, payload = self.request("POST", "/api/schedules", post_body)
            self.assertEqual(status, 400, payload)
            self.assertIn("mutation_id", json.dumps(payload))
            after_count = int(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE title = ?", (post_title,))[0][0])
            self.assertEqual(after_count, before_count)

            before_schedule = self.sqlite_all("SELECT title, version, updated_at FROM bot_schedules WHERE id = ?", (schedule["id"],))[0]
            status, payload = self.patch_schedule(schedule["id"], {"title": "must not patch", "mutation_id": invalid})
            self.assertEqual(status, 400, payload)
            self.assertIn("mutation_id", json.dumps(payload))
            after_schedule = self.sqlite_all("SELECT title, version, updated_at FROM bot_schedules WHERE id = ?", (schedule["id"],))[0]
            self.assertEqual(after_schedule, before_schedule)


class MigrationAndVersionCasTests(BrokerTestCase):
    def _recreate_db(self, partial: bool) -> None:
        self._stop_broker()
        if self.db_path.exists():
            self.db_path.unlink()
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("""
              CREATE TABLE tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'queued',
                assignees_json TEXT NOT NULL DEFAULT '[]',
                responded_json TEXT NOT NULL DEFAULT '[]',
                updates_json TEXT NOT NULL DEFAULT '[]',
                room_id TEXT,
                source_message_id INTEGER,
                latest_message_id INTEGER,
                latest_update TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL DEFAULT 'dashboard',
                auto_created INTEGER NOT NULL DEFAULT 0,
                priority TEXT NOT NULL DEFAULT 'normal',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                revision INTEGER NOT NULL DEFAULT 1%s
              )
            """ % (", version INTEGER NOT NULL DEFAULT 7" if partial else ""))
            conn.execute("""
              CREATE TABLE bot_schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bot_id TEXT NOT NULL,
                theme TEXT NOT NULL,
                title TEXT NOT NULL,
                why TEXT NOT NULL DEFAULT '',
                details TEXT NOT NULL DEFAULT '',
                scheduled_at TEXT NOT NULL,
                duration_min INTEGER NOT NULL DEFAULT 60,
                status TEXT NOT NULL DEFAULT 'pending',
                deferred_from TEXT,
                defer_reason TEXT NOT NULL DEFAULT '',
                task_id INTEGER,
                room_id TEXT,
                source TEXT NOT NULL DEFAULT 'hubbot',
                created_by TEXT NOT NULL DEFAULT 'hubbot',
                updated_by TEXT NOT NULL DEFAULT 'hubbot',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1
              )
            """)
            now = _now_iso()
            conn.execute(
                "INSERT INTO tasks (title, description, status, created_at, updated_at) VALUES ('legacy task', '', 'queued', ?, ?)",
                (now, now),
            )
            conn.execute(
                "INSERT INTO bot_schedules (bot_id, theme, title, why, scheduled_at, created_at, updated_at) VALUES ('legacy-bot', 'ops', 'legacy schedule', 'legacy', ?, ?, ?)",
                (T1, now, now),
            )
            conn.commit()
        finally:
            conn.close()
        self._start_broker()

    def test_populated_pre_a12_and_partially_migrated_dbs_open_twice_idempotently(self) -> None:
        for partial in (False, True):
            self._recreate_db(partial=partial)
            # Open the same migrated database twice; the second startup must hit
            # hasColumn guards without duplicate-column or version-query failures.
            self.restart_broker()
            task_cols = {row[1] for row in self.sqlite_all("PRAGMA table_info(tasks)")}
            sched_cols = {row[1] for row in self.sqlite_all("PRAGMA table_info(bot_schedules)")}
            self.assertIn("version", task_cols)
            self.assertIn("version", sched_cols)
            status, task_payload = self.request("GET", "/api/tasks/1")
            self.assertEqual(status, 200, task_payload)
            self.assertGreaterEqual(task_payload["task"]["version"], 1)
            status, sched_payload = self.request("GET", "/api/schedules/1")
            self.assertEqual(status, 200, sched_payload)
            self.assertGreaterEqual(sched_payload["schedule"]["version"], 1)
            if partial:
                self.assertEqual(self.sqlite_all("SELECT version FROM tasks WHERE id = 1")[0][0], 7)
            else:
                self.assertEqual(self.sqlite_all("SELECT version FROM tasks WHERE id = 1")[0][0], 1)
            self.assertEqual(self.sqlite_all("SELECT version FROM bot_schedules WHERE id = 1")[0][0], 1)

    def test_competing_same_version_writers_409_schema_and_zero_losing_side_effects(self) -> None:
        bot = self.create_peer("CasBot")
        sched = self.create_schedule(bot, title="cas schedule")
        version = sched["version"]
        before_events = int(self.sqlite_all("SELECT COUNT(*) FROM activity_events WHERE object_key = ?", (f"schedule:{sched['id']}",))[0][0])

        results: list[tuple[int, dict[str, Any]]] = []
        errors: list[BaseException] = []

        def writer(title: str) -> None:
            try:
                results.append(self.patch_schedule(sched["id"], {
                    "title": title,
                    "expected_version": version,
                    "mutation_id": "cas-" + title,
                }))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=writer, args=(f"winner-{idx}",)) for idx in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual([], errors)
        self.assertEqual(len(results), 2)
        statuses = sorted(status for status, _ in results)
        self.assertEqual(statuses, [200, 409], results)
        conflict = next(payload for status, payload in results if status == 409)
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["error"], "version_conflict")
        self.assertEqual(conflict["current_version"], version + 1)
        self.assertEqual(conflict["current"]["id"], sched["id"])
        self.assertEqual(conflict["current"]["version"], version + 1)
        final = self.get_schedule(sched["id"])
        self.assertEqual(final["version"], version + 1)
        after_events = int(self.sqlite_all("SELECT COUNT(*) FROM activity_events WHERE object_key = ?", (f"schedule:{sched['id']}",))[0][0])
        self.assertEqual(after_events - before_events, 1, "losing CAS writer must not append activity/notification side effects")

        task = self.create_task("cas task")
        first = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": "task winner", "expected_version": task["version"]})
        second = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": "task loser", "expected_version": task["version"]})
        self.assertEqual(first[0], 200, first)
        self.assertEqual(second[0], 409, second)
        self.assertEqual(second[1]["error"], "version_conflict")
        self.assertEqual(second[1]["current"]["title"], "task winner")

    def test_malformed_missing_and_legacy_version_behaviour(self) -> None:
        bot = self.create_peer("VersionBot")
        sched = self.create_schedule(bot, title="version validation")
        for bad in (0, -1, 1.5, "1", None, True):
            status, payload = self.patch_schedule(sched["id"], {"expected_version": bad, "duration_min": 75})
            self.assertEqual(status, 400, (bad, payload))
            self.assertEqual(payload["error"], "invalid_request")
        status, payload = self.patch_schedule(999999, {"expected_version": 1, "duration_min": 75})
        self.assertEqual(status, 404, payload)
        status, payload = self.patch_schedule(sched["id"], {"duration_min": 75})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["schedule"]["version"], sched["version"] + 1)
        self.assertEqual(payload["schedule"]["duration_min"], 75)

        task = self.create_task("legacy version task")
        for bad in (0, -2, 2.5, "1"):
            status, payload = self.request("PATCH", f"/api/tasks/{task['id']}", {"expected_version": bad, "title": "bad"})
            self.assertEqual(status, 400, (bad, payload))
        status, payload = self.request("PATCH", "/api/tasks/999999", {"expected_version": 1, "title": "missing"})
        self.assertEqual(status, 404, payload)
        status, payload = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": "legacy write"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["version"], task["version"] + 1)

    def test_wakeup_and_rearm_writes_bump_version_and_rearm_folds_to_one_bump(self) -> None:
        bot = self.create_peer("WakeBot")
        due = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="seconds").replace("+00:00", "Z")
        sched = self.create_schedule(bot, title="wake evidence", scheduled_at=due)
        before = self.get_schedule(sched["id"])
        status, sweep = self.request("POST", "/api/schedules/wakeup-sweep", {"force": True, "bot_id": bot})
        self.assertEqual(status, 200, sweep)
        self.assertTrue(any(row.get("schedule_id") == sched["id"] for row in sweep.get("woken", [])), sweep)
        after_wake = self.get_schedule(sched["id"])
        self.assertEqual(after_wake["version"], before["version"] + 1)
        self.assertEqual(after_wake["wakeup_count"], 1)
        self.assertIsNotNone(after_wake["last_wakeup_at"])

        status, rearmed = self.patch_schedule(sched["id"], {
            "re_arm": True,
            "status": "pending",
            "expected_version": after_wake["version"],
        })
        self.assertEqual(status, 200, rearmed)
        self.assertEqual(rearmed["schedule"]["version"], after_wake["version"] + 1, "re-arm must fold wake bookkeeping reset into the same single version bump")
        self.assertEqual(rearmed["schedule"]["wakeup_count"], 0)
        self.assertIsNone(rearmed["schedule"]["last_wakeup_at"])
        self.assertIsNone(rearmed["schedule"]["last_wakeup_message_id"])

    def test_create_only_prevents_six_hour_upsert_and_exact_approval_lookup_is_read_only(self) -> None:
        bot = self.create_peer("CreateOnlyBot")
        human = self.create_peer("HumanOwner", role="human")
        base = self.schedule_body(
            bot,
            title="same title",
            theme="same theme",
            scheduled_at=T1,
            create_only=True,
            mutation_id="create-only-1",
        )
        status, first = self.request("POST", "/api/schedules", base)
        self.assertEqual(status, 201, first)
        second_body = dict(base)
        second_body["mutation_id"] = "create-only-2"
        status, second = self.request("POST", "/api/schedules", second_body)
        self.assertEqual(status, 201, second)
        self.assertNotEqual(first["schedule"]["id"], second["schedule"]["id"], "create_only must never collapse into the 6h dedup upsert")
        legacy_body = self.schedule_body(bot, title="same title", theme="same theme", scheduled_at=T1)
        status, legacy = self.request("POST", "/api/schedules", legacy_body)
        self.assertEqual(status, 200, legacy)
        self.assertIn(legacy["schedule"]["id"], {first["schedule"]["id"], second["schedule"]["id"]})

        now = _now_iso()
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            for idx in range(205):
                title = "target approval" if idx == 0 else f"filler approval {idx}"
                conn.execute(
                    """INSERT INTO human_approvals
                    (requester_id, requester_alias, target_human_id, title, summary, status, created_at)
                    VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
                    (bot, "CreateOnlyBot", human, title, "exact lookup evidence", now),
                )
            conn.commit()
        finally:
            conn.close()
        status, listing = self.request("GET", "/api/approvals?limit=200")
        self.assertEqual(status, 200, listing)
        self.assertNotIn(1, [row["id"] for row in listing["approvals"]])
        status, exact = self.request("GET", "/api/approvals/1")
        self.assertEqual(status, 200, exact)
        self.assertEqual(exact["approval"]["id"], 1)
        self.assertEqual(exact["approval"]["status"], "pending")
        row = self.sqlite_all("SELECT status, decided_by, decided_at FROM human_approvals WHERE id = 1")[0]
        self.assertEqual(row, ("pending", None, None), "exact GET must not execute or mutate any decision")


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
        self.thread = threading.Thread(target=self._reader, name="workspace-cdp-reader", daemon=True)
        self.thread.start()

    def _reader(self):
        buf = b""
        try:
            while self.alive:
                try:
                    chunk = os.read(self.read_fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\0" in buf:
                    raw, buf = buf.split(b"\0", 1)
                    if not raw:
                        continue
                    try:
                        msg = json.loads(raw.decode("utf-8"))
                    except Exception:
                        continue
                    if "id" in msg:
                        with self.cond:
                            self.responses[int(msg["id"])] = msg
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
            msg = {"id": msg_id, "method": method, "params": params or {}}
            if session_id:
                msg["sessionId"] = session_id
            raw = json.dumps(msg, separators=(",", ":")).encode("utf-8") + b"\0"
            try:
                os.write(self.write_fd, raw)
            except OSError as exc:
                raise CDPError(f"CDP pipe write failed: {exc}; chrome stderr tail: {self.stderr_tail()}") from exc
        deadline = time.monotonic() + timeout
        with self.cond:
            while msg_id not in self.responses:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CDPError(f"CDP command timed out: {method}; chrome stderr tail: {self.stderr_tail()}")
                if not self.alive:
                    raise CDPError(f"CDP reader stopped during {method}: {self.reader_error!r}; chrome stderr tail: {self.stderr_tail()}")
                self.cond.wait(min(remaining, 0.5))
            msg = self.responses.pop(msg_id)
        if "error" in msg:
            raise CDPError(f"{method} failed: {msg['error']}")
        return msg.get("result") or {}

    def evaluate(self, session_id, expression, timeout=15):
        result = self.command("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
            "userGesture": True,
        }, session_id=session_id, timeout=timeout)
        if "exceptionDetails" in result:
            detail = result["exceptionDetails"]
            text = detail.get("text", "evaluation failed")
            exc = detail.get("exception") or {}
            if exc.get("description"):
                text += ": " + exc["description"]
            raise CDPError("Runtime.evaluate exception: " + text)
        return (result.get("result") or {}).get("value")


def _discover_chrome() -> str:
    for env_name in ("PEERS_CHROME_BIN", "CHROME_BIN", "CHROMIUM_BIN"):
        value = os.environ.get(env_name)
        if value and os.path.exists(value):
            return value
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if os.path.exists(mac):
        return mac
    for command in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(command)
        if found:
            return found
    raise AssertionError("Chrome/Chromium is required for the real-browser Gate 1 evidence tests")


def _chrome_process_env() -> dict[str, str]:
    env = os.environ.copy()
    dbus = env.get("DBUS_SESSION_BUS_ADDRESS", "")
    valid = False
    if dbus.startswith(("unix:path=", "tcp:", "nonce-tcp:")):
        valid = True
        if dbus.startswith("unix:path="):
            socket_path = dbus[len("unix:path="):].split(",", 1)[0]
            valid = os.path.exists(socket_path)
    if platform.system().lower() == "linux":
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/dev/null"
    elif dbus and not valid:
        env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    return env


class ChromeHarness:
    proc = None
    cdp = None
    tempdir = None
    stderr = bytearray()
    stderr_lock = threading.Lock()

    @classmethod
    def stderr_tail(cls):
        with cls.stderr_lock:
            return bytes(cls.stderr[-32768:]).decode("utf-8", "replace")

    @classmethod
    def start(cls):
        if cls.cdp is not None:
            return
        chrome = _discover_chrome()
        cls.tempdir = tempfile.TemporaryDirectory(prefix="workspace-gate-chrome-")
        args = [
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--disable-dev-shm-usage",
            "--user-data-dir=" + cls.tempdir.name,
            "--remote-debugging-pipe",
        ]
        if platform.system().lower() == "linux":
            args.append("--no-sandbox")
        p2c_r, p2c_w = os.pipe()
        c2p_r, c2p_w = os.pipe()
        cls.proc = subprocess.Popen(
            [sys.executable, "-c", FD_TRAMPOLINE, str(p2c_r), str(c2p_w), chrome] + args,
            pass_fds=(p2c_r, c2p_w),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=_chrome_process_env(),
        )
        os.close(p2c_r)
        os.close(c2p_w)

        def drain_stderr():
            try:
                while True:
                    chunk = os.read(cls.proc.stderr.fileno(), 4096)
                    if not chunk:
                        return
                    with cls.stderr_lock:
                        cls.stderr.extend(chunk)
                        if len(cls.stderr) > 32768:
                            del cls.stderr[:-32768]
            except OSError:
                return

        threading.Thread(target=drain_stderr, name="workspace-chrome-stderr", daemon=True).start()
        cls.cdp = PipeCDP(cls.proc, c2p_r, p2c_w, cls.stderr_tail)

    @classmethod
    def stop(cls):
        if cls.cdp:
            try:
                cls.cdp.command("Browser.close", timeout=3)
            except Exception:
                pass
        if cls.proc:
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                try:
                    cls.proc.wait(timeout=3)
                except Exception:
                    pass
        if cls.cdp:
            for fd in (cls.cdp.read_fd, cls.cdp.write_fd):
                try:
                    os.close(fd)
                except OSError:
                    pass
            cls.cdp.alive = False
        if cls.tempdir:
            cls.tempdir.cleanup()
        cls.proc = None
        cls.cdp = None
        cls.tempdir = None

    @classmethod
    def wait_js(cls, session_id, expression, timeout=10, description="DOM readiness"):
        deadline = time.monotonic() + timeout
        last_error = None
        while time.monotonic() < deadline:
            try:
                if cls.cdp.evaluate(session_id, expression, timeout=5):
                    return
            except Exception as exc:
                last_error = exc
            time.sleep(0.05)
        raise AssertionError(f"Timed out waiting for {description}; last error: {last_error!r}; chrome stderr tail: {cls.stderr_tail()}")

    @classmethod
    def mouse(cls, session_id, kind, x, y, button="left"):
        params = {"type": kind, "x": int(round(x)), "y": int(round(y)), "button": button}
        if kind in {"mousePressed", "mouseReleased"}:
            params["clickCount"] = 1
        if kind in {"mousePressed", "mouseMoved"}:
            params["buttons"] = 1
        cls.cdp.command("Input.dispatchMouseEvent", params, session_id=session_id, timeout=5)

    @classmethod
    def key_escape(cls, session_id):
        for kind in ("rawKeyDown", "keyUp"):
            cls.cdp.command("Input.dispatchKeyEvent", {
                "type": kind,
                "key": "Escape",
                "code": "Escape",
                "windowsVirtualKeyCode": 27,
                "nativeVirtualKeyCode": 27,
            }, session_id=session_id, timeout=5)

    @classmethod
    def boot_page(cls, url, width=1280, token=TOKEN, extra_prenav="", wait_for_live=True):
        browser_context = cls.cdp.command("Target.createBrowserContext", timeout=25)
        context_id = browser_context.get("browserContextId")
        target = cls.cdp.command("Target.createTarget", {"url": "about:blank", "browserContextId": context_id}, timeout=8)
        target_id = target.get("targetId")
        attached = cls.cdp.command("Target.attachToTarget", {"targetId": target_id, "flatten": True}, timeout=8)
        session_id = attached.get("sessionId")
        cls.cdp.command("Runtime.enable", session_id=session_id, timeout=8)
        cls.cdp.command("Page.enable", session_id=session_id, timeout=8)
        cls.cdp.command("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": 800, "deviceScaleFactor": 1, "mobile": width < 761,
        }, session_id=session_id, timeout=8)
        cls.cdp.command("Emulation.setTouchEmulationEnabled", {"enabled": width < 761, "maxTouchPoints": 5}, session_id=session_id, timeout=8)
        cls.cdp.command("Emulation.setTimezoneOverride", {"timezoneId": "Asia/Seoul"}, session_id=session_id, timeout=8)
        cls.cdp.command("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]}, session_id=session_id, timeout=8)
        cls.cdp.command("Emulation.setScrollbarsHidden", {"hidden": True}, session_id=session_id, timeout=8)
        prenav = r'''
(() => {
 try {
  localStorage.clear();
  sessionStorage.clear();
  localStorage.setItem('peers_bridge.lang','en');
  localStorage.setItem('peers_bridge.onboardingDismissed','1');
  localStorage.setItem('peers_bridge.reducedMotion','1');
  sessionStorage.setItem('peers_bridge.token', %s);
 } catch {}
 window.__esStats = {constructed:0, opens:0, errors:0, urls:[], instances:[], lastSeq:-1, lastEventType:'', events:[]};
 window.__chimeCount = 0;
 try {
  const NativeEventSource = window.EventSource;
  window.EventSource = function(url, config) {
   const es = new NativeEventSource(url, config);
   const record = {url:String(url), es, listeners:{}};
   window.__esStats.constructed += 1;
   window.__esStats.urls.push(String(url));
   window.__esStats.instances.push(record);
   const nativeAddEventListener = es.addEventListener.bind(es);
   es.addEventListener = function(type, listener, options) {
    if (!record.listeners[type]) record.listeners[type] = [];
    record.listeners[type].push(listener);
    const observingListener = event => {
     const seq = Number(event && event.lastEventId);
     if (Number.isSafeInteger(seq) && seq >= 0) window.__esStats.lastSeq = Math.max(window.__esStats.lastSeq, seq);
     const eventType = String(event && event.type || '');
     window.__esStats.lastEventType = eventType;
     const entry = {type:eventType, seq:Number.isSafeInteger(seq) ? seq : -1};
     if (eventType === 'message') entry.data = String(event && event.data || '');
     window.__esStats.events.push(entry);
     if (window.__esStats.events.length > 300) window.__esStats.events.shift();
     if (typeof listener === 'function') return listener.call(this, event);
     if (listener && typeof listener.handleEvent === 'function') return listener.handleEvent(event);
     return undefined;
    };
    return nativeAddEventListener(type, observingListener, options);
   };
   es.addEventListener('open', () => { window.__esStats.opens += 1; });
   es.addEventListener('error', () => { window.__esStats.errors += 1; });
   return es;
  };
  window.EventSource.prototype = NativeEventSource.prototype;
  window.__emitDeltaEvent = (type, payload, seq) => {
   const instances = window.__esStats.instances.filter(item => item.url.includes('mode=delta'));
   const record = instances[instances.length - 1];
   if (!record || !record.listeners[type] || !record.listeners[type].length) return false;
   const event = new MessageEvent(type, {data: JSON.stringify(payload), lastEventId: String(seq)});
   window.__esStats.lastSeq = Math.max(window.__esStats.lastSeq, Number(seq) || 0);
   window.__esStats.lastEventType = type;
   for (const listener of record.listeners[type]) {
    if (typeof listener === 'function') listener.call(record.es, event);
    else if (listener && typeof listener.handleEvent === 'function') listener.handleEvent(event);
   }
   return true;
  };
 } catch {}
 try {
  const NativeAudioContext = window.AudioContext || window.webkitAudioContext;
  if (NativeAudioContext) {
   const CountingAudioContext = function(...args) {
    window.__chimeCount += 1;
    return new NativeAudioContext(...args);
   };
   CountingAudioContext.prototype = NativeAudioContext.prototype;
   window.AudioContext = CountingAudioContext;
   if (window.webkitAudioContext) window.webkitAudioContext = CountingAudioContext;
  }
 } catch {}
 window.__snapshotRequests = 0;
 window.__inboxRequests = 0;
 window.__armDelayedSnapshot = false;
 window.__delayedSnapshotStarted = false;
 window.__releaseSnapshot = null;
 window.__failNextSchedulePatch = false;
 window.__copiedText = '';
 try {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async value => { window.__copiedText = String(value); } } });
 } catch {}
 const nativeFetch = window.fetch.bind(window);
 window.fetch = (input, init) => {
  const rawUrl = typeof input === 'string' ? input : String(input && input.url || '');
  const method = String(init && init.method || 'GET').toUpperCase();
  if (window.__failNextSchedulePatch && method === 'PATCH' && /\/api\/schedules\/\d+/.test(rawUrl)) {
   window.__failNextSchedulePatch = false;
   return Promise.resolve(new Response(JSON.stringify({error:'forced_schedule_failure'}), {status: 500, headers: {'Content-Type':'application/json'}}));
  }
  if (/\/api\/inbox(?:\?|\/|$)/.test(rawUrl)) {
   window.__inboxRequests += 1;
  }
  if (/\/api\/snapshot/.test(rawUrl)) {
   window.__snapshotRequests += 1;
   if (window.__armDelayedSnapshot) {
    window.__armDelayedSnapshot = false;
    window.__delayedSnapshotStarted = true;
    const pending = nativeFetch(input, init);
    return new Promise((resolve, reject) => {
     window.__releaseSnapshot = () => { pending.then(resolve, reject); };
    });
   }
  }
  return nativeFetch(input, init);
 };
%s
})();
''' % (json.dumps(token), extra_prenav)
        cls.cdp.command("Page.addScriptToEvaluateOnNewDocument", {"source": prenav}, session_id=session_id, timeout=8)
        cls.cdp.command("Page.navigate", {"url": url}, session_id=session_id, timeout=10)
        if wait_for_live:
            cls.wait_js(session_id, "document.readyState === 'complete' && document.getElementById('connection') && /LIVE/.test(document.getElementById('connection').textContent)", timeout=15, description="dashboard live boot")
        return context_id, target_id, session_id

    @classmethod
    def close_page(cls, context_id, target_id):
        if target_id:
            try:
                cls.cdp.command("Target.closeTarget", {"targetId": target_id}, timeout=4)
            except Exception:
                pass
        if context_id:
            try:
                cls.cdp.command("Target.disposeBrowserContext", {"browserContextId": context_id}, timeout=4)
            except Exception:
                pass


class RealChromeWorkspaceTests(BrokerTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ChromeHarness.start()

    @classmethod
    def tearDownClass(cls) -> None:
        ChromeHarness.stop()

    def boot_dashboard(self, hash_value: str = "#schedule", width: int = 1280, extra_prenav: str = "", leak_token_query: bool = False, wait_for_live: bool = True):
        query = "?token=copy-link-secret" if leak_token_query else ""
        return ChromeHarness.boot_page(f"{self.base}/dashboard{query}{hash_value}", width=width, extra_prenav=extra_prenav, wait_for_live=wait_for_live)

    def wait_schedule_ready(self, session_id: str, minimum_cards: int = 1) -> None:
        expr = """
(() => {
 const space = document.getElementById('scheduleSpace');
 const agenda = document.getElementById('schedAgendaView');
 if (!space || space.classList.contains('hidden') || !agenda) return false;
 const selector = agenda.hidden ? '#schedGrid .sched-card' : '#schedAgendaView .sched-agenda-card';
 return document.querySelectorAll(selector).length >= %d;
})()
""" % minimum_cards
        ChromeHarness.wait_js(
            session_id,
            expr,
            timeout=15,
            description="schedule cards",
        )

    def wait_timeline_card_settled(self, session_id: str, schedule_id: int, bot_id: str) -> None:
        expr = """
(() => {
 const card = document.querySelector('.sched-card[data-schedule-id="%d"]');
 const row = card && typeof card.closest === 'function' ? card.closest('.sched-grid-row') : null;
 return !!card && !card.classList.contains('is-gesture-preview') && !!row && row.getAttribute('data-bot-id') === %s && !document.querySelector('.sched-card-op-overlay[data-timeblock-gesture="1"]');
})()
""" % (schedule_id, json.dumps(bot_id))
        ChromeHarness.wait_js(session_id, expr, timeout=10, description="settled timeline card after gesture commit")

    def browser_fixture(self) -> dict[str, Any]:
        bot1 = self.create_peer("GestureBotA")
        bot2 = self.create_peer("GestureBotB")
        start = datetime.now(timezone.utc) + timedelta(hours=1)
        start = start.replace(minute=(start.minute // 15) * 15, second=0, microsecond=0)
        sched = self.create_schedule(
            bot1,
            title="gesture card",
            scheduled_at=start.isoformat(timespec="seconds").replace("+00:00", "Z"),
            duration_min=60,
        )
        short = self.create_schedule(
            bot1,
            title="short card",
            scheduled_at=(start + timedelta(hours=2)).isoformat(timespec="seconds").replace("+00:00", "Z"),
            duration_min=15,
        )
        clipped = self.create_schedule(
            bot2,
            title="clipped long card",
            scheduled_at=(datetime.now(timezone.utc) - timedelta(hours=30)).isoformat(timespec="seconds").replace("+00:00", "Z"),
            duration_min=900,
        )
        task1 = self.create_task("same drop title", assignees=[bot1])
        task2 = self.create_task("same drop title", assignees=[bot1])
        task3 = self.create_task("keyboard drop task", assignees=[bot1])
        return {"bot1": bot1, "bot2": bot2, "schedule": sched, "short": short, "clipped": clipped, "task1": task1, "task2": task2, "task3": task3, "start": start}

    def drag_points(self, session_id: str, schedule_id: int, grip: str) -> dict[str, Any]:
        expr = """
(() => {
 const card = document.querySelector('.sched-card[data-schedule-id="%s"]');
 if (!card) return null;
 card.scrollIntoView({block:'center', inline:'center'});
 const grip = card.querySelector('%s');
 const rows = [...document.querySelectorAll('#schedGrid .sched-grid-row')];
 const gr = grip.getBoundingClientRect();
 const cr = card.getBoundingClientRect();
 const rowRects = rows.map(row => { const r = row.getBoundingClientRect(); return {bot: row.getAttribute('data-bot-id'), top:r.top, bottom:r.bottom, y:r.top+r.height/2}; });
 return {x:gr.left+gr.width/2, y:gr.top+gr.height/2, cardX:cr.left+cr.width/2, cardY:cr.top+cr.height/2, rows:rowRects, width:cr.width};
})()
""" % (schedule_id, grip)
        value = ChromeHarness.cdp.evaluate(session_id, expr, timeout=5)
        self.assertIsNotNone(value, f"missing card/grip {schedule_id} {grip}")
        return value

    def mouse_drag(self, session_id: str, x: float, y: float, dx: float, dy: float, steps: int = 5, before_release: Callable[[], None] | None = None) -> None:
        ChromeHarness.mouse(session_id, "mouseMoved", x, y)
        ChromeHarness.mouse(session_id, "mousePressed", x, y)
        for idx in range(1, steps + 1):
            ChromeHarness.mouse(session_id, "mouseMoved", x + dx * idx / steps, y + dy * idx / steps)
            time.sleep(0.03)
        if before_release:
            before_release()
        ChromeHarness.mouse(session_id, "mouseReleased", x + dx, y + dy)

    def test_real_chrome_delta_live_message_effects_once_replay_delivery_failure_and_paused(self) -> None:
        bot_a = self.create_peer("DeltaParityBotA")
        bot_b = self.create_peer("DeltaParityBotB")
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard(
                "#board",
                width=1280,
                extra_prenav="try { localStorage.setItem('peers_bridge.soundAlert','1'); } catch {}",
            )
            ChromeHarness.wait_js(session_id, "window.__esStats.urls.some(url => url.includes('mode=delta'))", timeout=8, description="delta EventSource boot")

            first_text = "delta-live-once-probe"
            first = self.send_message("dashboard", first_text, from_id=bot_a, room_id=f"direct:{bot_a}")
            self.assertTrue(first.get("ok"), first)
            ChromeHarness.wait_js(session_id, "window.__chimeCount >= 1", timeout=5, description="real incoming message chime")
            ChromeHarness.wait_js(session_id, "[...document.querySelectorAll('#liveFlowList .live-flow-row')].some(row => row.textContent.includes('delta-live-once-probe'))", timeout=5, description="real incoming message flow row")
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__chimeCount", timeout=5)), 1, "one live message must produce exactly one chime")

            settled_seq = int(self.settle_delta_publication().get("event_seq") or 0)
            ChromeHarness.wait_js(session_id, "window.__esStats.lastSeq >= %d" % settled_seq, timeout=5, description="first delta publication settled")
            live_seq = int(ChromeHarness.cdp.evaluate(session_id, "window.__esStats.lastSeq", timeout=5))
            self.assertGreaterEqual(live_seq, 0)
            replay_probe = {
                "id": 999999001,
                "from_id": bot_a,
                "from_name": "DeltaParityBotA",
                "to_id": "dashboard",
                "to_name": "Dashboard",
                "text": "replayed-effects-must-not-fire",
                "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "room_id": f"direct:{bot_a}",
                "replayed": True,
                "mutation_id": "delta-replay-ui-probe",
                "event_seq": live_seq + 1,
            }
            emitted = ChromeHarness.cdp.evaluate(session_id, "window.__emitDeltaEvent('message', %s, %d)" % (json.dumps(replay_probe), live_seq + 1), timeout=5)
            self.assertTrue(emitted, "test harness must reach the real delta EventSource listener")
            time.sleep(0.35)
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__chimeCount", timeout=5)), 1, "replayed message rows must suppress live chime effects")
            replay_rows = int(ChromeHarness.cdp.evaluate(session_id, "[...document.querySelectorAll('#liveFlowList .live-flow-row')].filter(row => row.textContent.includes('replayed-effects-must-not-fire')).length", timeout=5))
            self.assertEqual(replay_rows, 0, "replayed message rows must suppress live flow effects")

            mutation_probe = dict(replay_probe)
            mutation_probe.update({
                "id": 999999002,
                "text": "dup-mutation-no-fire",
                "replayed": False,
                "mutation_id": "delta-duplicate-ui-probe",
                "event_seq": live_seq + 2,
            })
            emitted = ChromeHarness.cdp.evaluate(session_id, "window.__emitDeltaEvent('message', %s, %d)" % (json.dumps(mutation_probe), live_seq + 2), timeout=5)
            self.assertTrue(emitted)
            ChromeHarness.wait_js(session_id, "window.__chimeCount >= 2", timeout=5, description="first mutation effect chime")
            duplicate_probe = dict(mutation_probe)
            duplicate_probe.update({"id": 999999003, "event_seq": live_seq + 3})
            emitted = ChromeHarness.cdp.evaluate(session_id, "window.__emitDeltaEvent('message', %s, %d)" % (json.dumps(duplicate_probe), live_seq + 3), timeout=5)
            self.assertTrue(emitted)
            time.sleep(0.35)
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__chimeCount", timeout=5)), 2, "the same mutation_id must not produce a second chime")
            duplicate_rows = int(ChromeHarness.cdp.evaluate(session_id, "[...document.querySelectorAll('#liveFlowList .live-flow-row')].filter(row => row.textContent.includes('dup-mutation-no-fire')).length", timeout=5))
            self.assertEqual(duplicate_rows, 1, "the same mutation_id must not produce a second live flow row")

            ChromeHarness.close_page(context_id, target_id)
            context_id = target_id = session_id = None
            context_id, target_id, session_id = self.boot_dashboard(
                "#board",
                width=1280,
                extra_prenav="try { localStorage.setItem('peers_bridge.soundAlert','1'); } catch {}",
            )
            ChromeHarness.wait_js(session_id, "window.__esStats.urls.some(url => url.includes('mode=delta'))", timeout=8, description="delta EventSource reboot")

            ChromeHarness.cdp.evaluate(session_id, "document.getElementById('openMessenger').click(); true", timeout=5)
            ChromeHarness.wait_js(session_id, "document.getElementById('messengerDialog') && document.getElementById('messengerDialog').open", timeout=5, description="messenger open")
            status, heartbeat = self.request("POST", "/heartbeat", {"id": bot_b, "backend_status": "degraded", "backend_error": "forced delivery failure probe"})
            self.assertEqual(status, 200, heartbeat)
            self.assertTrue(heartbeat.get("ok"), heartbeat)
            failure_text = "Failed to deliver to OpenBot: forced delivery failure probe"
            failed = self.send_message("dashboard", failure_text, from_id=bot_b, room_id=f"direct:{bot_b}")
            self.assertTrue(failed.get("ok"), failed)
            ChromeHarness.cdp.evaluate(session_id, "window.__openRoomProbeDone = false; true", timeout=5)
            ChromeHarness.cdp.evaluate(session_id, """
(() => {
 const rooms = document.querySelectorAll('#ktmRoomList [data-room-id], #ktmRoomList button, #ktmRoomList .ktm-room');
 for (const row of rooms) {
  if ((row.getAttribute('data-room-id') || row.textContent || '').includes(%s) || (row.textContent || '').includes('DeltaParityBotB')) {
   row.click();
   return true;
  }
 }
 return false;
})()
""" % json.dumps(f"direct:{bot_b}"), timeout=5)
            ChromeHarness.cdp.evaluate(session_id, "if (!document.getElementById('messengerDialog').open) document.getElementById('openMessenger').click(); true", timeout=5)
            ChromeHarness.wait_js(session_id, "document.getElementById('ktmDegradedBanner') && !document.getElementById('ktmDegradedBanner').hidden", timeout=8, description="delivery failure degraded banner")
            banner_text = str(ChromeHarness.cdp.evaluate(session_id, "document.getElementById('ktmDegradedText') ? document.getElementById('ktmDegradedText').textContent : ''", timeout=5))
            self.assertIn("forced delivery failure probe", banner_text)
            ChromeHarness.key_escape(session_id)
            ChromeHarness.wait_js(session_id, "!document.getElementById('messengerDialog').open", timeout=5, description="messenger closed")

            pause_state = ChromeHarness.cdp.evaluate(session_id, "document.getElementById('pause').click(); ({pressed:document.getElementById('pause').getAttribute('aria-pressed'), noticeHidden:document.getElementById('pauseNotice').hidden, appPaused:document.getElementById('app').classList.contains('paused')})", timeout=5)
            self.assertEqual(pause_state, {"pressed": "true", "noticeHidden": False, "appPaused": True})
            paused_text = "paused-delta-message-probe"
            pre_pause_seq = int(self.snapshot().get("event_seq") or 0)
            paused_msg = self.send_message("dashboard", paused_text, from_id=bot_a, room_id=f"direct:{bot_a}")
            self.assertTrue(paused_msg.get("ok"), paused_msg)
            ChromeHarness.wait_js(
                session_id,
                "window.__esStats.lastSeq >= %d && window.__esStats.events.some(item => item.type === 'message' && item.seq >= %d && String(item.data || '').includes(%s))" % (pre_pause_seq + 1, pre_pause_seq + 1, json.dumps(paused_text)),
                timeout=5,
                description="paused delta message arrival",
            )
            paused_rows = int(ChromeHarness.cdp.evaluate(session_id, "[...document.querySelectorAll('#liveFlowList .live-flow-row')].filter(row => row.textContent.includes('paused-delta-message-probe')).length", timeout=5))
            self.assertEqual(paused_rows, 0, "paused mode must defer live flow rendering")
            ChromeHarness.cdp.evaluate(session_id, "document.getElementById('pause').click(); true", timeout=5)
            ChromeHarness.wait_js(session_id, "document.getElementById('pauseNotice').hidden && !document.getElementById('app').classList.contains('paused')", timeout=5, description="resume live view")
            ChromeHarness.wait_js(session_id, "[...document.querySelectorAll('#liveFlowList .live-flow-row')].some(row => row.textContent.includes('paused-delta-message-probe'))", timeout=5, description="deferred pulse visible after resume")
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_delta_pending_approval_updates_ceo_inbox_badge_live(self) -> None:
        bot = self.create_peer("InboxDeltaBot")
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#board", width=1280)
            ChromeHarness.wait_js(session_id, "window.__esStats.urls.some(url => url.includes('mode=delta'))", timeout=8, description="delta EventSource boot")
            ChromeHarness.wait_js(session_id, "window.__inboxRequests >= 1", timeout=8, description="initial CEO inbox load")
            baseline_requests = int(ChromeHarness.cdp.evaluate(session_id, "window.__inboxRequests", timeout=5))
            baseline_badge = ChromeHarness.cdp.evaluate(session_id, "({hidden:document.getElementById('ceoInboxBadge').hidden,text:document.getElementById('ceoInboxBadge').textContent})", timeout=5)
            self.assertTrue(baseline_badge["hidden"], baseline_badge)
            baseline_more_tools_dot = ChromeHarness.cdp.evaluate(session_id, "document.getElementById('moreToolsDot').hidden", timeout=5)
            self.assertTrue(baseline_more_tools_dot)

            status, created = self.request("POST", "/api/approvals", {
                "requester_id": bot,
                "title": "Delta inbox approval probe",
                "summary": "created after dashboard boot; badge must update over delta-triggered refresh",
            })
            self.assertEqual(status, 201, created)
            ChromeHarness.wait_js(session_id, "window.__inboxRequests > %d" % baseline_requests, timeout=8, description="delta-triggered CEO inbox refresh")
            ChromeHarness.wait_js(session_id, "!document.getElementById('ceoInboxBadge').hidden && document.getElementById('ceoInboxBadge').textContent === '1'", timeout=8, description="CEO inbox badge live update")
            ChromeHarness.wait_js(session_id, "!document.getElementById('moreToolsDot').hidden", timeout=8, description="more tools dot live update")
            label = str(ChromeHarness.cdp.evaluate(session_id, "document.getElementById('openCeoInboxBtn').getAttribute('aria-label') || ''", timeout=5))
            self.assertIn("1", label)
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_delta_schedule_row_version_monotonicity(self) -> None:
        bot = self.create_peer("ScheduleVersionBot")
        start = datetime.now(timezone.utc) + timedelta(hours=1)
        start = start.replace(minute=(start.minute // 15) * 15, second=0, microsecond=0)
        sched = self.create_schedule(
            bot,
            title="schedule delta version probe",
            scheduled_at=start.isoformat(timespec="seconds").replace("+00:00", "Z"),
            duration_min=60,
        )
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#schedule", width=1280)
            ChromeHarness.wait_js(session_id, "window.__esStats.urls.some(url => url.includes('mode=delta'))", timeout=8, description="delta EventSource boot")
            self.wait_schedule_ready(session_id, 1)
            card_expr = "document.querySelector('.sched-card[data-schedule-id=\\\"%d\\\"]')" % sched["id"]
            ChromeHarness.wait_js(session_id, "!!%s" % card_expr, timeout=10, description="schedule card initial render")

            status, newer75 = self.patch_schedule(sched["id"], {"duration_min": 75, "expected_version": sched["version"]})
            self.assertEqual(status, 200, newer75)
            status, newer90 = self.patch_schedule(sched["id"], {"duration_min": 90, "expected_version": newer75["schedule"]["version"]})
            self.assertEqual(status, 200, newer90)
            self.assertGreater(newer90["schedule"]["version"], newer75["schedule"]["version"])
            status, schedules_payload = self.request("GET", "/api/schedules")
            self.assertEqual(status, 200, schedules_payload)
            schedule_timezone = str(schedules_payload.get("timezone") or "UTC")
            expected_end = ChromeHarness.cdp.evaluate(session_id, "new Intl.DateTimeFormat('en-GB',{timeZone:%s,hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(%d))" % (json.dumps(schedule_timezone), int((start + timedelta(minutes=90)).timestamp() * 1000)), timeout=5)
            ChromeHarness.wait_js(session_id, "(() => { const card = %s; return !!card && card.title.includes(%s); })()" % (card_expr, json.dumps(str(expected_end))), timeout=10, description="newer schedule delta rendered in card")

            html = DASHBOARD_PATH.read_text(encoding="utf-8")
            lines = html.split("\n")
            def extract_function(name: str) -> str:
                starts = [i for i, line in enumerate(lines) if line.startswith(f"function {name}(")]
                self.assertEqual(len(starts), 1, f"expected one column-0 {name}")
                end = starts[0] + 1
                while end < len(lines) and lines[end] != "}":
                    end += 1
                self.assertLess(end, len(lines), f"missing column-0 close for {name}")
                return "\n".join(lines[starts[0] : end + 1])

            harness = "\n\n".join([
                "var _scheduleStateStore = null;",
                extract_function("getScheduleState"),
                extract_function("replaceScheduleRowInState"),
                """
const st = getScheduleState();
const base = {id: 424242, version: 5, scheduled_at: '2027-01-15T06:00:00Z', duration_min: 60, title: 'base'};
st.schedules = [base];
replaceScheduleRowInState({id: 424242, version: 4, scheduled_at: '2027-01-15T06:00:00Z', duration_min: 30, title: 'stale'});
const staleRejected = st.schedules[0].version === 5 && st.schedules[0].duration_min === 60;
replaceScheduleRowInState({id: 424242, version: 6, scheduled_at: '2027-01-15T06:00:00Z', duration_min: 90, title: 'newer'});
const newerAccepted = st.schedules[0].version === 6 && st.schedules[0].duration_min === 90;
console.log(JSON.stringify({staleRejected, newerAccepted, row: st.schedules[0]}));
""",
            ])
            node = shutil.which("node")
            self.assertIsNotNone(node, "node is required for the pure schedule-row monotonicity probe")
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as fh:
                fh.write(harness)
                harness_path = fh.name
            try:
                proc = subprocess.run([node, harness_path], capture_output=True, text=True, check=False, timeout=8)
            finally:
                Path(harness_path).unlink(missing_ok=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            pure_result = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(pure_result["staleRejected"], pure_result)
            self.assertTrue(pure_result["newerAccepted"], pure_result)
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_same_epoch_jumped_authoritative_snapshot_avoids_resync_storm(self) -> None:
        bot = self.create_peer("JumpedSnapshotBot")
        task = self.create_task("jumped snapshot task", assignees=[bot])
        hold_delta_prenav = r"""
try {
 window.__heldDeltaES = null;
 window.__releaseFirstDeltaES = null;
 window.__bootSnapshotPayload = null;
 const priorFetch = window.fetch;
 window.fetch = function(input, init) {
  const result = priorFetch(input, init);
  const rawUrl = typeof input === 'string' ? input : String(input && input.url || '');
  if (!window.__bootSnapshotPayload && rawUrl.indexOf('/api/snapshot') >= 0) {
   result.then(resp => resp.clone().json().then(data => { window.__bootSnapshotPayload = data; }).catch(() => {})).catch(() => {});
  }
  return result;
 };
 const PriorEventSource = window.EventSource;
 window.EventSource = function(url, config) {
  const urlText = String(url || '');
  if (!window.__heldDeltaES && urlText.indexOf('mode=delta') >= 0) {
   const listenerMap = {};
   const holder = {
    url: urlText,
    readyState: 0,
    onopen: null,
    onerror: null,
    onmessage: null,
    __inner: null,
    close: function() {
     this.readyState = 2;
     state.closed = true;
     if (this.__inner) this.__inner.close();
    },
    addEventListener: function(type, listener, options) {
     if (!listenerMap[type]) listenerMap[type] = [];
     listenerMap[type].push({listener: listener, options: options});
    },
    removeEventListener: function(type, listener) {
     const list = listenerMap[type] || [];
     listenerMap[type] = list.filter(item => item.listener !== listener);
    },
    dispatchEvent: function() { return true; }
   };
   const state = {closed: false, released: false, holder: holder};
   window.__releaseFirstDeltaES = function() {
    if (state.released || state.closed) return false;
    state.released = true;
    const inner = new PriorEventSource(url, config);
    holder.__inner = inner;
    Object.keys(listenerMap).forEach(function(type) {
     listenerMap[type].forEach(function(item) {
      inner.addEventListener(type, item.listener, item.options);
     });
    });
    inner.addEventListener('open', function(event) {
     if (typeof holder.onopen === 'function') holder.onopen.call(holder, event);
    });
    inner.addEventListener('error', function(event) {
     if (typeof holder.onerror === 'function') holder.onerror.call(holder, event);
    });
    return true;
   };
   window.__heldDeltaES = state;
   return holder;
  }
  return new PriorEventSource(url, config);
 };
 window.EventSource.prototype = PriorEventSource.prototype;
} catch {}
"""
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard(
                "#board", width=1280, extra_prenav=hold_delta_prenav, wait_for_live=False,
            )
            ChromeHarness.wait_js(session_id, "window.__heldDeltaES !== null && window.__bootSnapshotPayload !== null", timeout=10, description="held initial delta EventSource")
            initial_seq = int(ChromeHarness.cdp.evaluate(session_id, "window.__bootSnapshotPayload.event_seq", timeout=5))
            initial_epoch = str(ChromeHarness.cdp.evaluate(session_id, "window.__bootSnapshotPayload.stream_epoch", timeout=5))
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__snapshotRequests", timeout=5)), 1)
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__esStats.constructed", timeout=5)), 0)

            first_title = "jumped snapshot task — first mutation"
            final_title = "jumped snapshot task — barrier mutation"
            status, patch1 = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": first_title})
            self.assertEqual(status, 200, patch1)
            status, patch2 = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": final_title})
            self.assertEqual(status, 200, patch2)
            time.sleep(0.15)
            mutated = self.snapshot()
            jumped_seq = int(mutated["event_seq"])
            self.assertGreaterEqual(jumped_seq, initial_seq + 3, (initial_seq, jumped_seq))

            probe = self.open_delta(initial_seq, initial_epoch)
            try:
                initial_frame = probe.next_event(timeout=4)
            finally:
                probe.close()
            self.assertEqual(initial_frame["event"], "snapshot", initial_frame)
            self.assertEqual(int(initial_frame["id"]), jumped_seq, initial_frame)

            released = ChromeHarness.cdp.evaluate(session_id, "window.__releaseFirstDeltaES && window.__releaseFirstDeltaES()", timeout=5)
            self.assertTrue(released)
            ChromeHarness.wait_js(session_id, "document.getElementById('connection') && /LIVE/.test(document.getElementById('connection').textContent)", timeout=10, description="held delta stream live after release")
            card = "document.querySelector('.task-card[data-task-id=\"%d\"]')" % task["id"]
            ChromeHarness.wait_js(session_id, "(() => { const node = %s; return !!node && node.textContent.includes(%s); })()" % (card, json.dumps(final_title)), timeout=8, description="jumped authoritative snapshot rendered")
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__snapshotRequests", timeout=5)), 1)
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__esStats.constructed", timeout=5)), 1)

            live_title = "jumped snapshot task — live after barrier"
            status, patch3 = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": live_title})
            self.assertEqual(status, 200, patch3)
            ChromeHarness.wait_js(session_id, "(() => { const node = %s; return !!node && node.textContent.includes(%s); })()" % (card, json.dumps(live_title)), timeout=8, description="post-barrier live delta rendered")
            time.sleep(0.25)
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__snapshotRequests", timeout=5)), 1)
            self.assertEqual(int(ChromeHarness.cdp.evaluate(session_id, "window.__esStats.constructed", timeout=5)), 1)
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_eventsource_reconnect_and_delayed_snapshot_monotonicity(self) -> None:
        bot = self.create_peer("ReconnectBot")
        task = self.create_task("reconnect monotonic task", assignees=[bot])
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#board", width=1280)
            ChromeHarness.wait_js(session_id, "window.__esStats.urls.some(url => url.includes('mode=delta'))", timeout=8, description="delta EventSource boot")
            ChromeHarness.wait_js(session_id, "!!document.querySelector('.task-card[data-task-id=\"%d\"]')" % task["id"], timeout=8, description="board task card")

            baseline_requests = int(ChromeHarness.cdp.evaluate(session_id, "window.__snapshotRequests", timeout=5))
            ChromeHarness.cdp.evaluate(session_id, "window.__armDelayedSnapshot = true; document.getElementById('chatQuickToolsBellBtn').click(); document.querySelector('[data-cqt-tool=\"refresh\"]').click(); true", timeout=5)
            ChromeHarness.wait_js(session_id, "window.__delayedSnapshotStarted === true", timeout=5, description="delayed refresh request")
            new_title = "reconnect monotonic task — delta newer"
            status, patch = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": new_title})
            self.assertEqual(status, 200, patch)
            ChromeHarness.wait_js(session_id, "document.querySelector('.task-card[data-task-id=\\\"%d\\\"]') && document.querySelector('.task-card[data-task-id=\\\"%d\\\"]').textContent.includes('delta newer')" % (task["id"], task["id"]), timeout=8, description="newer delta applied to board")
            ChromeHarness.cdp.evaluate(session_id, "window.__releaseSnapshot && window.__releaseSnapshot(); true", timeout=5)
            time.sleep(0.8)
            still_new = ChromeHarness.cdp.evaluate(session_id, "document.querySelector('.task-card[data-task-id=\\\"%d\\\"]') && document.querySelector('.task-card[data-task-id=\\\"%d\\\"]').textContent.includes('delta newer')" % (task["id"], task["id"]), timeout=5)
            self.assertTrue(still_new, "delayed HTTP snapshot at the older watermark must not regress newer delta state")
            after_requests = int(ChromeHarness.cdp.evaluate(session_id, "window.__snapshotRequests", timeout=5))
            self.assertEqual(after_requests, baseline_requests + 1, "stale snapshot must be rejected locally rather than triggering a resync loop")

            constructed_before_restart = int(ChromeHarness.cdp.evaluate(session_id, "window.__esStats.constructed", timeout=5))
            self.restart_broker()
            ChromeHarness.wait_js(session_id, "document.getElementById('connection') && /LIVE/.test(document.getElementById('connection').textContent)", timeout=20, description="native EventSource reconnect after broker restart")
            time.sleep(1.0)
            stats = ChromeHarness.cdp.evaluate(session_id, "window.__esStats", timeout=5)
            self.assertGreaterEqual(stats["opens"], 2, stats)
            self.assertLessEqual(stats["constructed"] - constructed_before_restart, 1, "native reconnect must reuse EventSource; at most one generation-guarded resync may construct a replacement")
            urls = stats["urls"]
            self.assertTrue(any("mode=delta" in url and "last_event_id=" in url and "epoch=" in url for url in urls), urls)
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_pointer_move_resize_svg_clamp_and_escape_cancel(self) -> None:
        fixture = self.browser_fixture()
        sched = fixture["schedule"]
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#schedule", width=1280)
            self.wait_schedule_ready(session_id, 3)
            original = self.get_schedule(sched["id"])

            points = self.drag_points(session_id, sched["id"], ".sched-card-move-grip")
            row2 = next((row for row in points["rows"] if row["bot"] == fixture["bot2"]), None)
            self.assertIsNotNone(row2, points)
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            for idx in range(1, 5):
                ChromeHarness.mouse(session_id, "mouseMoved", x + 45 * idx / 4, y)
                time.sleep(0.03)
            # Scroll the timeline during the active gesture: timestamp math must use
            # scroll-adjusted pointer delta rather than raw clientX alone.
            ChromeHarness.cdp.evaluate(session_id, "document.getElementById('schedTimelineScroll').scrollLeft += 90; true", timeout=5)
            dy = row2["y"] - y
            for idx in range(1, 5):
                ChromeHarness.mouse(session_id, "mouseMoved", x + 45, y + dy * idx / 4)
                time.sleep(0.03)
            ChromeHarness.mouse(session_id, "mouseReleased", x + 45, y + dy)

            def moved_ok() -> bool:
                row = self.get_schedule(sched["id"])
                delta_ms = _parse_iso(row["scheduled_at"]) - _parse_iso(original["scheduled_at"])
                return row["bot_id"] == fixture["bot2"] and delta_ms == timedelta(minutes=45) and row["duration_min"] == original["duration_min"] and row["version"] == original["version"] + 1
            _wait_for(moved_ok, timeout=8, description="cross-row scroll-adjusted move commit")
            self.wait_timeline_card_settled(session_id, sched["id"], fixture["bot2"])

            after_move = self.get_schedule(sched["id"])
            points = self.drag_points(session_id, sched["id"], ".sched-card-resize-grip")
            resize_preview: dict[str, Any] = {}

            def capture_resize_preview() -> None:
                nonlocal_resize = ChromeHarness.cdp.evaluate(session_id, """
(() => new Promise(resolve => {
 const originalWidth = %.3f;
 const read = () => {
  const card = document.querySelector('.sched-card[data-schedule-id="%d"]');
  const svg = card && card.querySelector('.sched-chamfer-svg');
  return card && svg ? {width: parseFloat(card.style.width), viewBox: svg.getAttribute('viewBox'), overlay: !!document.querySelector('.sched-card-op-overlay[data-timeblock-gesture="1"]')} : null;
 };
 const deadline = performance.now() + 1200;
 const sample = () => {
  const value = read();
  if (!value || value.width > originalWidth + 1 || performance.now() >= deadline) {
   resolve(value);
   return;
  }
  setTimeout(sample, 25);
 };
 sample();
}))()
""" % (float(points.get("width") or 0), sched["id"]), timeout=5)
                resize_preview.update(nonlocal_resize or {})

            self.mouse_drag(session_id, points["x"], points["y"], 45, 0, before_release=capture_resize_preview)
            _wait_for(lambda: self.get_schedule(sched["id"])["duration_min"] == after_move["duration_min"] + 15, timeout=8, description="15-minute resize snap commit")
            self.wait_timeline_card_settled(session_id, sched["id"], fixture["bot2"])
            self.assertTrue(resize_preview.get("overlay"), resize_preview)
            self.assertGreaterEqual(float(resize_preview.get("width") or 0), 218.0, resize_preview)
            viewbox_width = float(str(resize_preview.get("viewBox", "0 0 0 0")).split()[2])
            self.assertAlmostEqual(viewbox_width, float(resize_preview["width"]), delta=1.5, msg="SVG chamfer viewBox must recalculate during resize preview")

            resized = self.get_schedule(sched["id"])
            points = self.drag_points(session_id, sched["id"], ".sched-card-resize-grip")
            self.mouse_drag(session_id, points["x"], points["y"], -2000, 0)
            _wait_for(lambda: self.get_schedule(sched["id"])["duration_min"] == 15, timeout=8, description="resize lower clamp commit")
            self.wait_timeline_card_settled(session_id, sched["id"], fixture["bot2"])
            self.assertEqual(self.get_schedule(sched["id"])["version"], resized["version"] + 1)

            before_escape = self.get_schedule(sched["id"])
            points = self.drag_points(session_id, sched["id"], ".sched-card-move-grip")
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            ChromeHarness.mouse(session_id, "mouseMoved", x + 45, y)
            time.sleep(0.1)
            ChromeHarness.key_escape(session_id)
            ChromeHarness.mouse(session_id, "mouseReleased", x + 45, y)
            time.sleep(0.7)
            after_escape = self.get_schedule(sched["id"])
            self.assertEqual(after_escape["version"], before_escape["version"], "Escape cancel must release without any PATCH/version bump")
            self.assertEqual(after_escape["scheduled_at"], before_escape["scheduled_at"])
            self.assertEqual(after_escape["duration_min"], before_escape["duration_min"])
            self.assertFalse(ChromeHarness.cdp.evaluate(session_id, "!!document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]')", timeout=5), "cancel must remove the per-row operation overlay")
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_deferred_schedule_rerender_during_pointer_gesture(self) -> None:
        fixture = self.browser_fixture()
        sched = fixture["schedule"]
        short = fixture["short"]
        probe_prenav = r"""
try {
 window.__seenDeltaData = [];
 window.__lastPointerId = 1;
 document.addEventListener('pointerdown', ev => { window.__lastPointerId = ev.pointerId; }, true);
 const PriorES = window.EventSource;
 window.EventSource = function(url, cfg) {
  const es = new PriorES(url, cfg);
  es.addEventListener('schedule', ev => { window.__seenDeltaData.push(String(ev && ev.data || '')); });
  return es;
 };
 window.EventSource.prototype = PriorES.prototype;
} catch {}
"""
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#schedule", width=1280, extra_prenav=probe_prenav)
            self.wait_schedule_ready(session_id, 3)
            original = self.get_schedule(sched["id"])
            short_version = short["version"]

            def trigger_interleaved_sse_update(title: str) -> str:
                nonlocal short_version
                status, patched = self.patch_schedule(short["id"], {"title": title, "expected_version": short_version})
                self.assertEqual(status, 200, patched)
                short_version = patched["schedule"]["version"]
                ChromeHarness.wait_js(
                    session_id,
                    "window.__seenDeltaData.some(raw => raw.includes(%s))" % json.dumps(title),
                    timeout=8,
                    description=f"interleaved SSE delta for {title}",
                )
                return str(ChromeHarness.cdp.evaluate(
                    session_id,
                    "(document.querySelector('.sched-card[data-schedule-id=\"%d\"]') || {}).textContent || ''" % short["id"],
                    timeout=5,
                ))

            # 1. Active resize + interleaved SSE rerender + lostpointercapture must not detach or cancel.
            points = self.drag_points(session_id, sched["id"], ".sched-card-resize-grip")
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            for idx in range(1, 5):
                ChromeHarness.mouse(session_id, "mouseMoved", x + 45 * idx / 4, y)
                time.sleep(0.02)
            ChromeHarness.wait_js(
                session_id,
                "Boolean(document.querySelector('.sched-card[data-schedule-id=\"%d\"].is-gesture-preview') && document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]'))" % sched["id"],
                timeout=5,
                description="active resize preview",
            )
            ChromeHarness.cdp.evaluate(session_id, "window.__dragCardRef = document.querySelector('.sched-card[data-schedule-id=\"%d\"]'); true" % sched["id"], timeout=5)
            short_text = trigger_interleaved_sse_update("sse-during-resize")
            self.assertNotIn("sse-during-resize", short_text, "renderScheduleView() must defer while pointer gesture is active")
            still_attached = ChromeHarness.cdp.evaluate(session_id, """
(() => {
 const card = window.__dragCardRef;
 if (card) {
  card.dispatchEvent(new PointerEvent('lostpointercapture', { pointerId: window.__lastPointerId, bubbles: true }));
 }
 return {
  connected: Boolean(card && card.isConnected),
  sameNode: card === document.querySelector('.sched-card[data-schedule-id="%d"]'),
  preview: Boolean(card && card.classList.contains('is-gesture-preview')),
  overlay: Boolean(document.querySelector('.sched-card-op-overlay[data-timeblock-gesture="1"]')),
 };
})()
""" % sched["id"], timeout=5)
            self.assertEqual(still_attached, {"connected": True, "sameNode": True, "preview": True, "overlay": True}, still_attached)
            ChromeHarness.mouse(session_id, "mouseReleased", x + 45, y)
            _wait_for(lambda: self.get_schedule(sched["id"])["duration_min"] == original["duration_min"] + 15, timeout=8, description="resize commit after interleaved SSE rerender")
            self.wait_timeline_card_settled(session_id, sched["id"], fixture["bot1"])
            ChromeHarness.wait_js(
                session_id,
                "((document.querySelector('.sched-card[data-schedule-id=\"%d\"]') || {}).textContent || '').includes('sse-during-resize')" % short["id"],
                timeout=5,
                description="deferred SSE title rendered after resize commit",
            )

            # 2. Pre-threshold (sub-5px) pointerdown defers SSE rerender and flushes on pointerup.
            after_resize = self.get_schedule(sched["id"])
            points = self.drag_points(session_id, sched["id"], ".sched-card-move-grip")
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            ChromeHarness.cdp.evaluate(session_id, "window.__tapCardRef = document.querySelector('.sched-card[data-schedule-id=\"%d\"]'); true" % sched["id"], timeout=5)
            short_text = trigger_interleaved_sse_update("sse-sub5px-flush")
            self.assertNotIn("sse-sub5px-flush", short_text, "renderScheduleView() must defer between pointerdown and 5px threshold")
            self.assertTrue(ChromeHarness.cdp.evaluate(session_id, "Boolean(window.__tapCardRef && window.__tapCardRef.isConnected)", timeout=5))
            ChromeHarness.mouse(session_id, "mouseReleased", x, y)
            ChromeHarness.wait_js(
                session_id,
                "((document.querySelector('.sched-card[data-schedule-id=\"%d\"]') || {}).textContent || '').includes('sse-sub5px-flush')" % short["id"],
                timeout=5,
                description="sub-5px tap deferred render flush",
            )
            ChromeHarness.cdp.evaluate(session_id, "const closeBtn = document.getElementById('schedInspCloseBtn'); if (closeBtn && !document.getElementById('scheduleInspectorDrawer').hidden) closeBtn.click(); true", timeout=5)

            # 3. Dragged out and back to original slot (!changed, no PATCH) flushes deferred SSE render.
            points = self.drag_points(session_id, sched["id"], ".sched-card-move-grip")
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            ChromeHarness.mouse(session_id, "mouseMoved", x + 45, y)
            ChromeHarness.wait_js(session_id, "Boolean(document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]'))", timeout=5, description="active move before return")
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            short_text = trigger_interleaved_sse_update("sse-noop-flush")
            self.assertNotIn("sse-noop-flush", short_text)
            ChromeHarness.mouse(session_id, "mouseReleased", x, y)
            ChromeHarness.wait_js(
                session_id,
                "!document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]') && ((document.querySelector('.sched-card[data-schedule-id=\"%d\"]') || {}).textContent || '').includes('sse-noop-flush')" % short["id"],
                timeout=5,
                description="no-op drag deferred render flush",
            )
            self.assertEqual(self.get_schedule(sched["id"])["version"], after_resize["version"])

            # 4. Escape cancel flushes deferred SSE render without PATCH.
            points = self.drag_points(session_id, sched["id"], ".sched-card-move-grip")
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            ChromeHarness.mouse(session_id, "mouseMoved", x + 45, y)
            ChromeHarness.wait_js(session_id, "Boolean(document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]'))", timeout=5, description="active move before Escape")
            short_text = trigger_interleaved_sse_update("sse-escape-flush")
            self.assertNotIn("sse-escape-flush", short_text)
            ChromeHarness.key_escape(session_id)
            ChromeHarness.mouse(session_id, "mouseReleased", x + 45, y)
            ChromeHarness.wait_js(
                session_id,
                "!document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]') && ((document.querySelector('.sched-card[data-schedule-id=\"%d\"]') || {}).textContent || '').includes('sse-escape-flush')" % short["id"],
                timeout=5,
                description="Escape cancel deferred render flush",
            )
            self.assertEqual(self.get_schedule(sched["id"])["version"], after_resize["version"])

            # 5. Window blur cancels active gesture and flushes deferred SSE render.
            points = self.drag_points(session_id, sched["id"], ".sched-card-move-grip")
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            ChromeHarness.mouse(session_id, "mouseMoved", x + 45, y)
            ChromeHarness.wait_js(session_id, "Boolean(document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]'))", timeout=5, description="active move before blur")
            short_text = trigger_interleaved_sse_update("sse-blur-flush")
            self.assertNotIn("sse-blur-flush", short_text)
            ChromeHarness.cdp.evaluate(session_id, "window.dispatchEvent(new Event('blur')); true", timeout=5)
            ChromeHarness.mouse(session_id, "mouseReleased", x + 45, y)
            ChromeHarness.wait_js(
                session_id,
                "!document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]') && ((document.querySelector('.sched-card[data-schedule-id=\"%d\"]') || {}).textContent || '').includes('sse-blur-flush')" % short["id"],
                timeout=5,
                description="blur cancel deferred render flush",
            )

            # 6. Explicit view-mode navigation cancels a stuck gesture instead of blocking render.
            points = self.drag_points(session_id, sched["id"], ".sched-card-move-grip")
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            ChromeHarness.mouse(session_id, "mouseMoved", x + 45, y)
            ChromeHarness.wait_js(session_id, "Boolean(document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]'))", timeout=5, description="active move before view switch")
            ChromeHarness.cdp.evaluate(session_id, "document.getElementById('schedViewWeekBtn').click(); true", timeout=5)
            ChromeHarness.mouse(session_id, "mouseReleased", x + 45, y)
            ChromeHarness.wait_js(
                session_id,
                "document.getElementById('schedViewWeekBtn').getAttribute('aria-pressed') === 'true' && !document.querySelector('.sched-card-op-overlay[data-timeblock-gesture=\"1\"]')",
                timeout=8,
                description="view-mode switch cancels stuck gesture",
            )
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_409_intervening_edit_and_500_rollback(self) -> None:
        fixture = self.browser_fixture()
        sched = fixture["schedule"]
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#schedule", width=1280)
            self.wait_schedule_ready(session_id, 3)
            original = self.get_schedule(sched["id"])
            points = self.drag_points(session_id, sched["id"], ".sched-card-move-grip")
            x, y = points["x"], points["y"]
            ChromeHarness.mouse(session_id, "mouseMoved", x, y)
            ChromeHarness.mouse(session_id, "mousePressed", x, y)
            ChromeHarness.mouse(session_id, "mouseMoved", x + 45, y)
            time.sleep(0.1)
            status, intervening = self.patch_schedule(sched["id"], {"title": "intervening authoritative edit", "expected_version": original["version"]})
            self.assertEqual(status, 200, intervening)
            ChromeHarness.mouse(session_id, "mouseReleased", x + 45, y)
            time.sleep(1.0)
            final = self.get_schedule(sched["id"])
            self.assertEqual(final["title"], "intervening authoritative edit")
            self.assertEqual(final["scheduled_at"], original["scheduled_at"], "409 must reconcile current authoritative state, never clobber it with stale rollback")
            self.assertEqual(final["version"], original["version"] + 1)

            before_500 = self.get_schedule(sched["id"])
            ChromeHarness.cdp.evaluate(session_id, "window.__failNextSchedulePatch = true; true", timeout=5)
            points = self.drag_points(session_id, sched["id"], ".sched-card-resize-grip")
            self.mouse_drag(session_id, points["x"], points["y"], 90, 0)
            time.sleep(1.0)
            after_500 = self.get_schedule(sched["id"])
            self.assertEqual(after_500["duration_min"], before_500["duration_min"])
            self.assertEqual(after_500["version"], before_500["version"])
            card_text = ChromeHarness.cdp.evaluate(session_id, "(document.querySelector('.sched-card[data-schedule-id=\\\"%d\\\"] .sched-card-time') || {}).textContent" % sched["id"], timeout=5)
            expected_hm = re.search(r"T(\d\d:\d\d)", before_500["scheduled_at"])
            self.assertIsNotNone(expected_hm)
            self.assertTrue(card_text, "card must still be rendered after forced 500 rollback")
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_timeblock_drops_create_only_short_clipped_and_keyboard_path(self) -> None:
        fixture = self.browser_fixture()
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#schedule", width=1280)
            self.wait_schedule_ready(session_id, 3)
            cards = ChromeHarness.cdp.evaluate(session_id, "[...document.querySelectorAll('#schedGrid .sched-card')].map(card => ({id: card.getAttribute('data-schedule-id'), width: card.getBoundingClientRect().width, text: card.textContent}))", timeout=5)
            self.assertTrue(any(card["id"] == str(fixture["short"]["id"]) and card["width"] >= 40 for card in cards), cards)
            self.assertTrue(any(card["id"] == str(fixture["clipped"]["id"]) for card in cards), cards)

            def drop_task(task_id: int) -> None:
                expr = """
(() => {
 const pill = document.querySelector('.sched-task-pill[data-task-id="%d"]');
 const row = document.querySelector('#schedGrid .sched-grid-row[data-bot-id="%s"]');
 const slot = row && row.querySelector('.sched-slot[data-slot-iso]');
 if (!pill || !slot) return false;
 const dt = new DataTransfer();
 pill.dispatchEvent(new DragEvent('dragstart', {bubbles:true, cancelable:true, dataTransfer:dt}));
 slot.dispatchEvent(new DragEvent('dragover', {bubbles:true, cancelable:true, dataTransfer:dt}));
 slot.dispatchEvent(new DragEvent('drop', {bubbles:true, cancelable:true, dataTransfer:dt}));
 return true;
})()
""" % (task_id, fixture["bot1"])
                self.assertTrue(ChromeHarness.cdp.evaluate(session_id, expr, timeout=5))

            before_rows = self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE title = 'same drop title' AND bot_id = ?", (fixture["bot1"],))[0][0]
            drop_task(fixture["task1"]["id"])
            drop_task(fixture["task2"]["id"])
            _wait_for(lambda: int(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE title = 'same drop title' AND bot_id = ?", (fixture["bot1"],))[0][0]) >= before_rows + 2, timeout=8, description="two create_only timeblock drops")
            rows = self.sqlite_all("SELECT id, task_id FROM bot_schedules WHERE title = 'same drop title' AND bot_id = ? ORDER BY id", (fixture["bot1"],))
            self.assertGreaterEqual(len(rows), before_rows + 2)
            task_rows = [row for row in rows if row[1] in {fixture["task1"]["id"], fixture["task2"]["id"]}]
            self.assertEqual(len({row[0] for row in task_rows}), 2, "two same-title task drops must create two rows rather than overwrite through the 6h upsert")
            for task in (fixture["task1"], fixture["task2"]):
                status, current = self.request("GET", f"/api/tasks/{task['id']}")
                self.assertEqual(status, 200, current)
                self.assertEqual(current["task"]["status"], task["status"], "timeblock creation must never PATCH task status")
                self.assertIsNone(current["task"].get("due_at"), "timeblock creation must never PATCH task due_at")

            expr = """
(() => {
 const pill = document.querySelector('.sched-task-pill[data-task-id="%d"]');
 const row = document.querySelector('#schedGrid .sched-grid-row[data-bot-id="%s"]');
 const slots = row ? [...row.querySelectorAll('.sched-slot[data-slot-iso]')] : [];
 if (!pill || slots.length < 2) return false;
 pill.click();
 slots[1].click();
 return true;
})()
""" % (fixture["task3"]["id"], fixture["bot1"])
            self.assertTrue(ChromeHarness.cdp.evaluate(session_id, expr, timeout=5))
            _wait_for(lambda: bool(self.sqlite_all("SELECT id FROM bot_schedules WHERE title = 'keyboard drop task' AND task_id = ?", (fixture["task3"]["id"],))), timeout=8, description="keyboard/tap timeblock selection")
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_workspace_routes_objects_copy_link_history_and_local_preferences(self) -> None:
        bot = self.create_peer("RouteBot")
        target_task = self.create_task("route target task", assignees=[bot])
        for idx in range(130):
            self.create_task(f"route filler {idx}", assignees=[bot])
        future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds").replace("+00:00", "Z")
        target_schedule = self.create_schedule(bot, title="route target schedule", scheduled_at=future)
        human = self.create_peer("RouteHuman", role="human")
        now = _now_iso()
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            for idx in range(55):
                title = "route target approval" if idx == 0 else f"route approval filler {idx}"
                conn.execute(
                    "INSERT INTO human_approvals (requester_id, requester_alias, target_human_id, title, summary, status, created_at) VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                    (bot, "RouteBot", human, title, "approval route evidence", now),
                )
            conn.commit()
        finally:
            conn.close()

        prenav = "try { localStorage.setItem('peers_bridge.boardViewMode','list'); localStorage.setItem('peers_bridge.boardDensity','comfortable'); } catch {}"
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#board?viewMode=board&sort=title.asc&groupBy=priority&density=compact&q=route", width=1280, extra_prenav=prenav, leak_token_query=True)
            ChromeHarness.wait_js(session_id, "document.getElementById('boardSpace') && !document.getElementById('boardSpace').hidden", timeout=10, description="board route surface")
            local_prefs = ChromeHarness.cdp.evaluate(session_id, "({view: localStorage.getItem('peers_bridge.boardViewMode'), density: localStorage.getItem('peers_bridge.boardDensity')})", timeout=5)
            self.assertEqual(local_prefs, {"view": "list", "density": "comfortable"}, "applying a shared v2 route must not overwrite receiver-saved local layout preferences")
            ChromeHarness.wait_js(session_id, "!!document.getElementById('boardCopyLinkBtn')", timeout=8, description="copy link button")
            ChromeHarness.cdp.evaluate(session_id, "document.getElementById('boardCopyLinkBtn').click(); true", timeout=5)
            _wait_for(lambda: bool(ChromeHarness.cdp.evaluate(session_id, "window.__copiedText", timeout=5)), timeout=5, description="clipboard copy")
            copied = ChromeHarness.cdp.evaluate(session_id, "window.__copiedText", timeout=5)
            self.assertNotIn("copy-link-secret", copied)
            self.assertNotIn("token=", copied)
            self.assertTrue(copied.startswith(self.base + "/dashboard#board?"), copied)
            self.assertEqual(copied, self.base + "/dashboard#board?q=route&sort=title.asc&groupBy=priority&density=compact", copied)

            # Back/forward use the same single route dispatcher as boot.
            ChromeHarness.cdp.evaluate(session_id, "location.hash = '#schedule'; true", timeout=5)
            ChromeHarness.wait_js(session_id, "document.getElementById('scheduleSpace') && !document.getElementById('scheduleSpace').classList.contains('hidden')", timeout=8, description="schedule hash surface")
            ChromeHarness.cdp.evaluate(session_id, "history.back(); true", timeout=5)
            ChromeHarness.wait_js(session_id, "document.getElementById('boardSpace') && !document.getElementById('boardSpace').hidden", timeout=8, description="history.back board surface")
            ChromeHarness.cdp.evaluate(session_id, "history.forward(); true", timeout=5)
            ChromeHarness.wait_js(session_id, "document.getElementById('scheduleSpace') && !document.getElementById('scheduleSpace').classList.contains('hidden')", timeout=8, description="history.forward schedule surface")

            # Exact object routes resolve objects outside initially bounded lists.
            ChromeHarness.cdp.evaluate(session_id, "location.hash = '#object=task:%d'; true" % target_task["id"], timeout=5)
            ChromeHarness.wait_js(session_id, "document.getElementById('taskInspectorId') && document.getElementById('taskInspectorId').value === '%d' && !document.getElementById('taskInspectorDrawer').hidden" % target_task["id"], timeout=10, description="exact task object route")
            ChromeHarness.cdp.evaluate(session_id, "location.hash = '#object=schedule:%d'; true" % target_schedule["id"], timeout=5)
            ChromeHarness.wait_js(session_id, "!document.getElementById('scheduleInspectorDrawer').hidden && document.getElementById('schedInspTitle').textContent.includes('route target schedule')", timeout=10, description="exact schedule object route")
            ChromeHarness.cdp.evaluate(session_id, "location.hash = '#object=approval:1'; true", timeout=5)
            ChromeHarness.wait_js(session_id, "!!document.querySelector('#ceoInboxList [data-approval-id=\"1\"]')", timeout=10, description="exact approval object route")
            approval_row = self.sqlite_all("SELECT status, decided_by, decided_at FROM human_approvals WHERE id = 1")[0]
            self.assertEqual(approval_row, ("pending", None, None), "object route focus must not execute any approval decision")
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)

    def test_real_chrome_mobile_first_route_explicit_view_and_delayed_push(self) -> None:
        fixture = self.browser_fixture()
        context_id = target_id = session_id = None
        try:
            context_id, target_id, session_id = self.boot_dashboard("#schedule", width=360)
            self.wait_schedule_ready(session_id, 1)
            mobile_mode = ChromeHarness.cdp.evaluate(session_id, "({agendaHidden: document.getElementById('schedAgendaView').hidden, timelineHidden: document.getElementById('schedTimelineScroll').hidden})", timeout=5)
            self.assertEqual(mobile_mode, {"agendaHidden": False, "timelineHidden": True}, "first-load mobile #schedule must default to agenda when the user has not picked a view")
            ChromeHarness.close_page(context_id, target_id)
            context_id = target_id = session_id = None

            context_id, target_id, session_id = self.boot_dashboard("#schedule?viewMode=day", width=360)
            self.wait_schedule_ready(session_id, 1)
            explicit_mode = ChromeHarness.cdp.evaluate(session_id, "({agendaHidden: document.getElementById('schedAgendaView').hidden, timelineHidden: document.getElementById('schedTimelineScroll').hidden})", timeout=5)
            self.assertEqual(explicit_mode, {"agendaHidden": True, "timelineHidden": False}, "explicit mobile route viewMode=day sets userPickedView before mode entry")
            ChromeHarness.close_page(context_id, target_id)
            context_id = target_id = session_id = None

            room_hash = "#room=" + urllib.parse.quote(f"schedule:{fixture['schedule']['id']}", safe="")
            context_id, target_id, session_id = self.boot_dashboard(room_hash, width=1280)
            ChromeHarness.wait_js(session_id, "document.getElementById('messengerDialog') && document.getElementById('messengerDialog').open", timeout=12, description="delayed object-room push auto-open")
            self.assertEqual(ChromeHarness.cdp.evaluate(session_id, "location.hash", timeout=5), room_hash, "push/object room hash must never be overwritten by rendering")
        finally:
            if session_id:
                ChromeHarness.close_page(context_id, target_id)


class DashboardStaticHygieneTests(unittest.TestCase):
    def test_zero_forbidden_dom_sinks_and_inline_scripts_pass_node_check(self) -> None:
        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(forbidden, html)
        scripts = [match.group(1) for match in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]
        self.assertEqual(len(scripts), 2, f"expected exactly two inline scripts, got {len(scripts)}")
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for the inline-script syntax gate")
        for idx, script in enumerate(scripts):
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                fh.write(script)
                fh.flush()
                proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check:\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
