"""Issue #256 regression tests: bandwidth, compression, alert-lite payloads."""

from __future__ import annotations

import codecs
import gzip
import http.client
import json
import os
import queue
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
import zlib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-bandwidth-compression-token"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class BrokerHarness:
    """Starts the real broker on an ephemeral port with an isolated DB."""

    def __init__(self, extra_env: dict[str, str] | None = None) -> None:
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.tmp = Path(tempfile.mkdtemp(prefix="peers-bandwidth-test-"))
        self.db_path = self.tmp / "peers.db"
        self.extra_env = {
            "CLAUDE_PEERS_SNAPSHOT_COALESCE_MS": "0",
            "CLAUDE_PEERS_ACTIVITY_SNAPSHOT_COALESCE_MS": "400",
            "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
        }
        if extra_env:
            self.extra_env.update(extra_env)
        self.proc: subprocess.Popen[bytes] | None = None
        self._streams: list[SSEStreamClient] = []

    def start(self) -> "BrokerHarness":
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "CLAUDE_PEERS_ATTACHMENT_DIR": str(self.tmp / "attachments"),
            }
        )
        env.update(self.extra_env)
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"broker exited early with code {self.proc.returncode}")
            try:
                status, _, _ = self.request_raw("GET", "/health", auth=False)
                if status == 200:
                    return self
            except Exception:
                pass
            time.sleep(0.05)
        raise RuntimeError("broker failed to start in time")

    def stop(self) -> None:
        for stream in self._streams:
            stream.close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=3.0)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def request_raw(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        *,
        auth: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        hdrs: dict[str, str] = {}
        if auth:
            hdrs["Authorization"] = f"Bearer {TOKEN}"
        if headers:
            hdrs.update(headers)
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, raw
        finally:
            conn.close()

    def request_json(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        status, _, raw = self.request_raw(method, path, payload)
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw.strip() else {}
        except Exception:
            parsed = {"raw": raw.decode("utf-8", errors="replace")}
        return status, parsed

    def post(self, path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self.request_json("POST", path, payload)

    def get_json(self, path: str) -> tuple[int, dict[str, Any]]:
        return self.request_json("GET", path)

    def register_bot(self, alias: str, pid: int, summary: str | None = None) -> str:
        status, reg = self.post(
            "/register",
            {
                "pid": pid,
                "cwd": "/tmp",
                "git_root": None,
                "tty": None,
                "summary": summary if summary is not None else f"{alias} worker",
                "logical_name": alias,
            },
        )
        if status != 200:
            raise AssertionError(f"register failed: {status} {reg}")
        return str(reg["id"])

    def create_human(self, alias: str = "Operator") -> str:
        status, human = self.post(
            "/api/peers", {"alias": alias, "role": "human", "summary": "Human Operator"}
        )
        if status != 201:
            raise AssertionError(f"create human failed: {status} {human}")
        return str(human["id"])

    def create_service_peer(self, alias: str) -> dict[str, Any]:
        status, peer = self.post(
            "/api/peers",
            {
                "kind": "service",
                "alias": alias,
                "role": "muse",
                "summary": "Service peer",
                "service_config": {
                    "adapter": "web",
                    "provider": "muse",
                    "endpoint": "https://muse.ai/",
                    "driver": "auto",
                },
            },
        )
        if status != 201:
            raise AssertionError(f"create service peer failed: {status} {peer}")
        return peer

    def open_sse(self, path: str, headers: dict[str, str] | None = None) -> "SSEStreamClient":
        client = SSEStreamClient(self.port, path, headers=headers)
        self._streams.append(client)
        return client


class SSEStreamClient:
    """Streaming SSE reader that transparently decodes gzip when negotiated."""

    def __init__(self, port: int, path: str, headers: dict[str, str] | None = None) -> None:
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._stop = threading.Event()
        self._buffer = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._decompressor: Any = None
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.5)
        req_headers = {
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {TOKEN}",
        }
        if headers:
            req_headers.update(headers)
        self.conn.request("GET", path, headers=req_headers)
        self.response = self.conn.getresponse()
        self.status = self.response.status
        self.headers = {k.lower(): v for k, v in self.response.getheaders()}
        if self.status != 200:
            raw = self.response.read()
            self.close()
            raise AssertionError(
                f"SSE {path} returned HTTP {self.status}: {raw.decode('utf-8', errors='replace')}"
            )
        encoding = (self.headers.get("content-encoding") or "").lower()
        if "gzip" in encoding:
            self._decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    raw = self.response.read1(4096)
                except (socket.timeout, TimeoutError):
                    continue
                except Exception:
                    return
                if not raw:
                    return
                if self._decompressor is not None:
                    try:
                        raw = self._decompressor.decompress(raw)
                    except Exception:
                        return
                    if not raw:
                        continue
                self._buffer += self._decoder.decode(raw)
                while "\n\n" in self._buffer:
                    frame, self._buffer = self._buffer.split("\n\n", 1)
                    event_name = ""
                    data_lines: list[str] = []
                    for line in frame.splitlines():
                        if line.startswith("event:"):
                            event_name = line[len("event:"):].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[len("data:"):].lstrip())
                    if not data_lines:
                        continue
                    raw_data = "\n".join(data_lines)
                    try:
                        payload = json.loads(raw_data)
                    except Exception:
                        payload = {"raw": raw_data}
                    self.events.put((event_name or "message", payload))
        except Exception:
            return

    def next_event(self, timeout: float = 3.0) -> tuple[str, Any]:
        return self.events.get(timeout=timeout)

    def assert_no_event(self, wait_s: float = 0.35) -> None:
        try:
            event = self.events.get(timeout=wait_s)
        except queue.Empty:
            return
        raise AssertionError(f"Expected no SSE event, but received: {event[0]} {event[1]}")

    def close(self) -> None:
        self._stop.set()
        try:
            self.response.close()
        except Exception:
            pass
        try:
            self.conn.close()
        except Exception:
            pass
        if hasattr(self, "_thread"):
            self._thread.join(timeout=1.0)


class BandwidthAndCompressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.broker = BrokerHarness().start()
        self.addCleanup(self.broker.stop)

    def _event_seq(self) -> int:
        status, snap = self.broker.get_json("/api/snapshot")
        self.assertEqual(status, 200, snap)
        return int(snap["event_seq"])

    def _peer_from_snapshot(self, snapshot: dict[str, Any], peer_id: str) -> dict[str, Any]:
        for peer in snapshot.get("peers", []):
            if peer.get("id") == peer_id:
                return peer
        raise AssertionError(f"peer {peer_id} missing from snapshot")

    def test_non_service_cloud_poll_emits_no_snapshot(self) -> None:
        bot_id = self.broker.register_bot("PlainPollBot", 5101)
        stream = self.broker.open_sse("/api/stream")
        ev, initial = stream.next_event()
        self.assertEqual(ev, "snapshot")
        seq_before = self._event_seq()

        status, polled = self.broker.post(
            "/poll-messages", {"id": bot_id, "bridge_mode": "cloud"}
        )
        self.assertEqual(status, 200, polled)
        self.assertIn("messages", polled)

        stream.assert_no_event(0.4)
        self.assertEqual(self._event_seq(), seq_before)

    def test_non_service_cloud_send_missing_to_id_emits_no_snapshot(self) -> None:
        bot_id = self.broker.register_bot("PlainSendBot", 5102)
        stream = self.broker.open_sse("/api/stream")
        ev, _ = stream.next_event()
        self.assertEqual(ev, "snapshot")
        seq_before = self._event_seq()

        status, sent = self.broker.post(
            "/send-message",
            {"from_id": bot_id, "text": "missing recipient", "bridge_mode": "cloud"},
        )
        self.assertEqual(status, 200, sent)
        self.assertFalse(sent.get("ok"))
        self.assertIn("to_id", str(sent.get("error", "")))

        # Non-vacuous: validation fails after the cloud-status check, and the
        # sender still exists/online.
        status, peers = self.broker.get_json("/api/peers")
        self.assertEqual(status, 200, peers)
        sender = next(p for p in peers["peers"] if p["id"] == bot_id)
        self.assertEqual(sender["status"], "online")

        stream.assert_no_event(0.4)
        self.assertEqual(self._event_seq(), seq_before)

    def test_service_cloud_poll_flips_once_then_is_quiet(self) -> None:
        peer = self.broker.create_service_peer("CloudPollBot")
        peer_id = str(peer["id"])
        status, peers_before = self.broker.get_json("/api/peers")
        self.assertEqual(status, 200, peers_before)
        before = next(p for p in peers_before["peers"] if p["id"] == peer_id)
        self.assertFalse(before["service_config"]["cloud_connected"])

        stream = self.broker.open_sse("/api/stream")
        ev, _ = stream.next_event()
        self.assertEqual(ev, "snapshot")

        status, polled = self.broker.post(
            "/poll-messages", {"id": peer_id, "bridge_mode": "cloud"}
        )
        self.assertEqual(status, 200, polled)
        self.assertIn("messages", polled)

        # Service bot flips cloud_connected 0 -> 1 and broadcasts once.
        ev, snapshot = stream.next_event(timeout=2.0)
        self.assertEqual(ev, "snapshot")
        peer_view = self._peer_from_snapshot(snapshot, peer_id)
        self.assertTrue(peer_view["service_config"]["cloud_connected"])
        stream.assert_no_event(0.3)
        seq_after_flip = self._event_seq()

        status, polled_again = self.broker.post(
            "/poll-messages", {"id": peer_id, "bridge_mode": "cloud"}
        )
        self.assertEqual(status, 200, polled_again)
        stream.assert_no_event(0.4)
        self.assertEqual(self._event_seq(), seq_after_flip)

    def test_activity_detail_throttling_and_unchanged_noops(self) -> None:
        bot_id = self.broker.register_bot("ActivityBot", 5103)
        stream = self.broker.open_sse("/api/stream")
        ev, _ = stream.next_event()
        self.assertEqual(ev, "snapshot")

        # idle -> working is a state change: immediate snapshot.
        status, act = self.broker.post(
            "/activity", {"id": bot_id, "activity": "working", "activity_detail": "step 1"}
        )
        self.assertEqual(status, 200, act)
        ev, snapshot = stream.next_event(timeout=1.0)
        self.assertEqual(ev, "snapshot")
        self.assertEqual(self._peer_from_snapshot(snapshot, bot_id)["activity"], "working")

        # detail-only change is delayed by ACTIVITY_SNAPSHOT_COALESCE_MS (400ms).
        started = time.monotonic()
        status, act = self.broker.post(
            "/activity", {"id": bot_id, "activity": "working", "activity_detail": "step 2"}
        )
        self.assertEqual(status, 200, act)
        stream.assert_no_event(0.15)
        ev, snapshot = stream.next_event(timeout=2.0)
        elapsed = time.monotonic() - started
        self.assertEqual(ev, "snapshot")
        self.assertGreaterEqual(elapsed, 0.3)
        self.assertEqual(
            self._peer_from_snapshot(snapshot, bot_id)["activity_detail"], "step 2"
        )

        # Unchanged /activity and /heartbeat must emit ZERO snapshots (guards the
        # truthy "none" string bug).
        status, act = self.broker.post(
            "/activity", {"id": bot_id, "activity": "working", "activity_detail": "step 2"}
        )
        self.assertEqual(status, 200, act)
        stream.assert_no_event(0.3)

        status, hb = self.broker.post(
            "/heartbeat", {"id": bot_id, "activity": "working", "activity_detail": "step 2"}
        )
        self.assertEqual(status, 200, hb)
        self.assertTrue(hb["ok"])
        stream.assert_no_event(0.3)

    def test_roster_changes_are_immediate_and_flush_cancels_activity_timer(self) -> None:
        status, host = self.broker.post(
            "/register",
            {
                "pid": 5104,
                "cwd": "/tmp",
                "git_root": None,
                "tty": None,
                "summary": "Host runtime",
                "logical_name": "RosterHost",
                "kind": "openbot-host",
                "agents": [
                    {"id": "agent-a", "name": "Alpha"},
                    {"id": "agent-b", "name": "Beta"},
                ],
            },
        )
        self.assertEqual(status, 200, host)
        host_id = str(host["id"])
        stream = self.broker.open_sse("/api/stream")
        ev, _ = stream.next_event()
        self.assertEqual(ev, "snapshot")

        # Roster add broadcasts immediately, not on the 400ms activity timer.
        started = time.monotonic()
        status, hb = self.broker.post(
            "/heartbeat",
            {
                "id": host_id,
                "agents": [
                    {"id": "agent-a", "name": "Alpha"},
                    {"id": "agent-b", "name": "Beta"},
                    {"id": "agent-c", "name": "Gamma"},
                ],
            },
        )
        self.assertEqual(status, 200, hb)
        ev, _ = stream.next_event(timeout=1.0)
        self.assertEqual(ev, "snapshot")
        self.assertLess(time.monotonic() - started, 0.35)

        # Roster remove broadcasts immediately as well.
        started = time.monotonic()
        status, hb = self.broker.post(
            "/heartbeat",
            {"id": host_id, "agents": [{"id": "agent-a", "name": "Alpha"}]},
        )
        self.assertEqual(status, 200, hb)
        ev, _ = stream.next_event(timeout=1.0)
        self.assertEqual(ev, "snapshot")
        self.assertLess(time.monotonic() - started, 0.35)

        # Put the host into working with baseline detail.
        status, act = self.broker.post(
            "/activity", {"id": host_id, "activity": "working", "activity_detail": "base"}
        )
        self.assertEqual(status, 200, act)
        ev, _ = stream.next_event(timeout=1.0)
        self.assertEqual(ev, "snapshot")

        # A detail-only tick schedules the slow activity timer...
        status, act = self.broker.post(
            "/activity", {"id": host_id, "activity": "working", "activity_detail": "tick"}
        )
        self.assertEqual(status, 200, act)
        # ...then an immediate state change flushes now and cancels that timer.
        status, act = self.broker.post(
            "/activity", {"id": host_id, "activity": "idle", "activity_detail": ""}
        )
        self.assertEqual(status, 200, act)
        ev, _ = stream.next_event(timeout=0.5)
        self.assertEqual(ev, "snapshot")
        # No second (delayed) snapshot should arrive after the cancelled timer.
        stream.assert_no_event(0.65)

    def test_gzip_sse_dashboard_delta_flush_and_disconnect_cleanup(self) -> None:
        bot_id = self.broker.register_bot("GzipStreamBot", 5105)
        gzip_headers = {"Accept-Encoding": "gzip"}

        dash = self.broker.open_sse("/api/stream", headers=gzip_headers)
        try:
            self.assertEqual(dash.headers.get("content-encoding"), "gzip")
            self.assertEqual(dash.headers.get("cache-control"), "no-cache, no-transform")
            self.assertIn("accept-encoding", (dash.headers.get("vary") or "").lower())
            self.assertEqual(dash.headers.get("x-accel-buffering"), "no")

            # Initial frame is sync-flushed promptly.
            ev, initial = dash.next_event(timeout=2.0)
            self.assertEqual(ev, "snapshot")
            self.assertIn("peers", initial)

            # Subsequent frame also flushes promptly through Z_SYNC_FLUSH.
            status, act = self.broker.post(
                "/activity", {"id": bot_id, "activity": "working", "activity_detail": "gz1"}
            )
            self.assertEqual(status, 200, act)
            ev, snapshot = dash.next_event(timeout=2.0)
            self.assertEqual(ev, "snapshot")
            self.assertEqual(
                self._peer_from_snapshot(snapshot, bot_id)["activity"], "working"
            )
        finally:
            dash.close()

        delta = self.broker.open_sse("/api/stream?mode=delta", headers=gzip_headers)
        try:
            self.assertEqual(delta.headers.get("content-encoding"), "gzip")
            self.assertEqual(delta.headers.get("cache-control"), "no-cache, no-transform")
            self.assertIn("accept-encoding", (delta.headers.get("vary") or "").lower())
            self.assertEqual(delta.headers.get("x-accel-buffering"), "no")

            ev, initial = delta.next_event(timeout=2.0)
            self.assertEqual(ev, "snapshot")
            self.assertIn("event_seq", initial)

            status, act = self.broker.post(
                "/activity", {"id": bot_id, "activity": "idle", "activity_detail": ""}
            )
            self.assertEqual(status, 200, act)
            ev, delta_snapshot = delta.next_event(timeout=2.0)
            self.assertEqual(ev, "snapshot")
            self.assertEqual(
                self._peer_from_snapshot(delta_snapshot, bot_id)["activity"], "idle"
            )
        finally:
            delta.close()

        # Dead compressed subscribers are cleaned up: further broadcasts and
        # requests do not break the broker, and a fresh stream still works.
        time.sleep(0.2)
        status, act = self.broker.post(
            "/activity", {"id": bot_id, "activity": "working", "activity_detail": "after-close"}
        )
        self.assertEqual(status, 200, act)
        status, health = self.broker.get_json("/health")
        self.assertEqual(status, 200, health)
        fresh = self.broker.open_sse("/api/stream", headers=gzip_headers)
        try:
            ev, _ = fresh.next_event(timeout=2.0)
            self.assertEqual(ev, "snapshot")
        finally:
            fresh.close()

    def test_alerts_stream_stays_uncompressed_and_alert_lite_payload(self) -> None:
        human_id = self.broker.create_human()
        bot_id = self.broker.register_bot("AlertLiteBot", 5106)

        alerts = self.broker.open_sse(
            "/api/stream?mode=alerts", headers={"Accept-Encoding": "gzip"}
        )
        try:
            self.assertIsNone(alerts.headers.get("content-encoding"))
            self.assertEqual(alerts.headers.get("cache-control"), "no-store")
            ev, init = alerts.next_event(timeout=2.0)
            self.assertEqual(ev, "alert_init")
            self.assertIn("peers", init)

            # 399 Hangul + emoji straddling the 400-code-point clip boundary.
            original_text = ("가" * 399) + ("😀" * 20)
            expected_text = original_text[:400] + "…"
            trace = {
                "version": 2,
                "duration_ms": 1234,
                "provider": "openai-compat",
                "model": "mock-model",
                "llm_calls": 1,
                "tool_calls": 1,
                "error_count": 0,
                "spans": [
                    {
                        "id": "span-1",
                        "kind": "llm",
                        "label": "plan",
                        "start_ms": 0,
                        "duration_ms": 800,
                        "status": "ok",
                    }
                ],
            }
            status, sent = self.broker.post(
                "/send-message",
                {
                    "from_id": bot_id,
                    "to_id": "human",
                    "text": original_text,
                    "trace": trace,
                },
            )
            self.assertEqual(status, 200, sent)
            self.assertTrue(sent["ok"])

            ev, message = alerts.next_event(timeout=2.0)
            self.assertEqual(ev, "message")
            self.assertNotIn("trace", message)
            self.assertEqual(message["text"], expected_text)
            self.assertEqual(len(message["text"]), 401)
            # Must be valid UTF-8 (no broken UTF-16 surrogate pairs).
            message["text"].encode("utf-8", "strict")
            for key in (
                "id",
                "from_id",
                "to_id",
                "room_id",
                "from_alias",
                "from_display_name",
                "text",
                "attachments",
                "sent_at",
            ):
                self.assertIn(key, message)
            msg_id = message["id"]
            self.assertEqual(message["from_id"], bot_id)
            self.assertEqual(message["to_id"], human_id)
            self.assertEqual(message["from_display_name"], "AlertLiteBot")

            # Dashboard/API history keeps the full text and trace intact.
            status, _, raw = self.broker.request_raw("GET", "/api/messages")
            self.assertEqual(status, 200)
            history = json.loads(raw.decode("utf-8"))
            stored = next(m for m in history["messages"] if m["id"] == msg_id)
            self.assertEqual(stored["text"], original_text)
            self.assertEqual(stored["trace"]["version"], 2)
            self.assertEqual(stored["trace"]["duration_ms"], 1234)
        finally:
            alerts.close()

    def test_json_read_endpoints_gzip_when_large(self) -> None:
        bot_id = self.broker.register_bot("JsonGzipBot", 5107)
        human_id = self.broker.create_human("JsonGzipHuman")
        gzip_headers = {"Accept-Encoding": "gzip"}

        # Seed enough peers to push /api/peers past 4096 bytes.
        created_bots = [bot_id]
        for i in range(12):
            created_bots.append(
                self.broker.register_bot(f"PeerSeed{i}", 5200 + i, summary="S" * 300)
            )

        def seed_until(path: str, seed_one, limit: int) -> int:
            for _ in range(limit):
                status, _, raw = self.broker.request_raw("GET", path)
                self.assertEqual(status, 200)
                if len(raw) >= 4096:
                    return len(raw)
                seed_one()
            status, _, raw = self.broker.request_raw("GET", path)
            self.assertEqual(status, 200)
            self.assertGreaterEqual(len(raw), 4096, f"{path} payload stayed below 4096 bytes")
            return len(raw)

        # /api/peers
        extra_seq = iter(range(7000, 7100))
        seed_until(
            "/api/peers",
            lambda: self.broker.register_bot(f"ExtraPeer{next(extra_seq)}", int(time.time() * 1000) % 9000 + 6000, summary="P" * 300),
            25,
        )
        status, headers, raw = self.broker.request_raw(
            "GET", "/api/peers", headers=gzip_headers
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("content-encoding"), "gzip")
        peers_payload = json.loads(gzip.decompress(raw).decode("utf-8"))
        self.assertIn(bot_id, {p["id"] for p in peers_payload["peers"]})

        # /api/messages
        status, sent = self.broker.post(
            "/send-message",
            {
                "from_id": bot_id,
                "to_id": human_id,
                "text": "M" * 6000,
            },
        )
        self.assertEqual(status, 200, sent)
        self.assertTrue(sent["ok"])
        seed_until("/api/messages", lambda: None, 1)
        status, headers, raw = self.broker.request_raw(
            "GET", "/api/messages", headers=gzip_headers
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("content-encoding"), "gzip")
        messages_payload = json.loads(gzip.decompress(raw).decode("utf-8"))
        self.assertTrue(any(m["text"] == "M" * 6000 for m in messages_payload["messages"]))

        # /api/tasks
        def add_task() -> None:
            status, created = self.broker.post(
                "/api/tasks",
                {
                    "title": f"LargeTask-{time.time_ns()}-{'T' * 300}",
                    "assignees": [bot_id],
                    "status": "in_progress",
                },
            )
            self.assertEqual(status, 201, created)

        seed_until("/api/tasks", add_task, 20)
        status, headers, raw = self.broker.request_raw(
            "GET", "/api/tasks", headers=gzip_headers
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("content-encoding"), "gzip")
        tasks_payload = json.loads(gzip.decompress(raw).decode("utf-8"))
        self.assertTrue(tasks_payload["tasks"])
        self.assertIn("counts", tasks_payload)


class GzipDisabledTests(unittest.TestCase):
    def setUp(self) -> None:
        self.broker = BrokerHarness(extra_env={"CLAUDE_PEERS_SSE_GZIP": "0"}).start()
        self.addCleanup(self.broker.stop)

    def test_sse_gzip_kill_switch_disables_dashboard_and_delta(self) -> None:
        bot_id = self.broker.register_bot("GzipOffBot", 5301)
        headers = {"Accept-Encoding": "gzip"}

        dash = self.broker.open_sse("/api/stream", headers=headers)
        try:
            self.assertIsNone(dash.headers.get("content-encoding"))
            self.assertEqual(dash.headers.get("cache-control"), "no-store")
            ev, initial = dash.next_event(timeout=2.0)
            self.assertEqual(ev, "snapshot")
            self.assertIn("peers", initial)
            status, act = self.broker.post(
                "/activity", {"id": bot_id, "activity": "working", "activity_detail": "plain"}
            )
            self.assertEqual(status, 200, act)
            ev, snapshot = dash.next_event(timeout=2.0)
            self.assertEqual(ev, "snapshot")
            self.assertEqual(
                next(p for p in snapshot["peers"] if p["id"] == bot_id)["activity"],
                "working",
            )
        finally:
            dash.close()

        delta = self.broker.open_sse("/api/stream?mode=delta", headers=headers)
        try:
            self.assertIsNone(delta.headers.get("content-encoding"))
            ev, initial = delta.next_event(timeout=2.0)
            self.assertEqual(ev, "snapshot")
            self.assertIn("event_seq", initial)
        finally:
            delta.close()


if __name__ == "__main__":
    unittest.main()
