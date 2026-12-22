"""HubBot cross-room visibility: digest, peer rooms, since_id deltas, outreach clear.

Runs the real `broker.remote-hub.ts` subprocess against an ephemeral SQLite DB,
plus a tiny loopback mock of the Rust HubBot sidecar that records
`POST /internal/outreach/clear` calls.
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-cross-room-vis-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _now_iso(delta_seconds: float = 0.0) -> str:
    moment = datetime.now(timezone.utc) + timedelta(seconds=delta_seconds)
    return moment.isoformat().replace("+00:00", "Z")


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _wait_for(predicate: Callable[[], Any], timeout: float = 8.0, interval: float = 0.05, description: str = "condition") -> Any:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001 - retry poll
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}: {last_error}")


class MockRustSidecar:
    """Records Rust-sidecar calls (especially /internal/outreach/clear)."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except json.JSONDecodeError:
                    body = {"raw": raw.decode("utf-8", errors="replace")}
                with outer.lock:
                    outer.requests.append(
                        {
                            "method": method,
                            "path": self.path.split("?", 1)[0],
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": body,
                        }
                    )
                payload = json.dumps({"ok": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self) -> None:
                self._handle("POST")

            def do_GET(self) -> None:
                self._handle("GET")

            def do_PUT(self) -> None:
                self._handle("PUT")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"

    def clear(self) -> None:
        with self.lock:
            self.requests.clear()

    def snapshot(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.requests)

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class CrossRoomVisibilityTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.mock_rust = MockRustSidecar()
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_RUST_URL": self.mock_rust.base_url,
            }
        )
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(self._health_ok, timeout=12.0, description="broker health")
        except Exception:
            self._stop_broker()
            self.mock_rust.close()
            self.tmp.cleanup()
            raise

    def tearDown(self) -> None:
        self._stop_broker()
        self.mock_rust.close()
        self.tmp.cleanup()

    def _stop_broker(self) -> None:
        proc = getattr(self, "proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)

    def _health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    # --- helpers -----------------------------------------------------------
    def _req(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        authenticated: bool = True,
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {}
        if authenticated:
            headers["Authorization"] = f"Bearer {TOKEN}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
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

    def _sqlite_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.execute("PRAGMA busy_timeout=3000")
        return conn

    def _sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = self._sqlite_conn()
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def _sqlite_one(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        conn = self._sqlite_conn()
        try:
            return conn.execute(sql, params).fetchone()
        finally:
            conn.close()

    def _create_peer(self, alias: str, role: str = "bot", **extra: Any) -> str:
        body: dict[str, Any] = {
            "alias": alias,
            "kind": "peer",
            "role": role,
            "summary": f"{alias} test peer",
        }
        body.update(extra)
        status, payload = self._req("POST", "/api/peers", body)
        self.assertEqual(status, 201, payload)
        peer_id = str(payload["id"])
        if role != "human":
            self._sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def _insert_message(
        self,
        from_id: str,
        to_id: str,
        text: str,
        room_id: str | None,
        *,
        sent_at: str | None = None,
        from_kind: str = "peer",
        from_alias: str | None = None,
    ) -> int:
        conn = self._sqlite_conn()
        try:
            cursor = conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
                "VALUES (?, ?, ?, ?, 1, ?, ?, NULL, ?, NULL)",
                (from_id, to_id, text, sent_at or _now_iso(), from_alias, from_kind, room_id),
            )
            conn.commit()
            return int(cursor.lastrowid)
        finally:
            conn.close()

    def _context(self) -> dict[str, Any]:
        status, payload = self._req("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, payload)
        return payload


class CrossRoomDigestTests(CrossRoomVisibilityTestBase):
    def test_direct_peer_and_legacy_human_messages_appear_without_hubbot(self) -> None:
        human = self._create_peer("김대표", "human")
        bot_a = self._create_peer("리서처")
        bot_b = self._create_peer("개발자")

        # Web/mobile human→bot 1:1 messages sent without an explicit room_id are
        # stored as legacy unscoped rows (room_id NULL) with human from_id and
        # bot to_id — the digest must still classify them as direct:<bot>.
        status, legacy = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human,
                "to_id": bot_a,
                "text": "인간이 봇에게 보낸 레거시 1:1 메시지",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201, legacy)
        self.assertIsNone(legacy.get("room_id"))
        stored = self._sqlite_one("SELECT room_id FROM messages WHERE id = ?", (legacy["id"],))
        self.assertIsNone(stored[0])

        # Explicit direct:<bot> room human→bot.
        status, direct_human = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human,
                "to_id": bot_a,
                "room_id": f"direct:{bot_a}",
                "text": "인간이 direct 방에 남긴 1:1 메시지",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201, direct_human)

        # Bot→human 1:1 reply in direct:<bot>.
        status, direct_bot = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_a,
                "to_id": human,
                "room_id": f"direct:{bot_a}",
                "text": "봇이 인간에게 회신한 1:1 메시지",
            },
        )
        self.assertEqual(status, 201, direct_bot)

        # Bot↔bot message without an explicit room_id is canonicalized to peer:*.
        status, peer_sent = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_a,
                "to_id": bot_b,
                "text": "봇 대 봇 협업 메시지",
            },
        )
        self.assertEqual(status, 201, peer_sent)
        expected_peer_room = f"peer:{min(bot_a, bot_b)}:{max(bot_a, bot_b)}"
        self.assertEqual(peer_sent.get("room_id"), expected_peer_room)

        # from_id='hubbot' must always be excluded.
        hubbot_row = self._insert_message(
            "hubbot", bot_a, "허브봇이 보낸 메시지는 제외되어야 함", f"direct:{bot_a}"
        )
        # Transient filler text is filtered out.
        self._insert_message(bot_a, human, "작업을 끊지 않고 계속 진행 중", f"direct:{bot_a}")
        # Outside the 2-hour window is excluded.
        self._insert_message(
            bot_a, human, "세 시간 전 오래된 메시지", f"direct:{bot_a}", sent_at=_now_iso(-3 * 3600)
        )
        # Blank text is excluded.
        self._insert_message(bot_a, human, "   ", f"direct:{bot_a}")

        context = self._context()
        items = context.get("recent_cross_room_activity")
        self.assertIsInstance(items, list)
        self.assertGreater(len(items), 0)

        texts = [str(item.get("text") or "") for item in items]
        for expected in (
            "인간이 봇에게 보낸 레거시 1:1 메시지",
            "인간이 direct 방에 남긴 1:1 메시지",
            "봇이 인간에게 회신한 1:1 메시지",
            "봇 대 봇 협업 메시지",
        ):
            self.assertIn(expected, texts)
        self.assertNotIn("허브봇이 보낸 메시지는 제외되어야 함", texts)
        self.assertNotIn("작업을 끊지 않고 계속 진행 중", texts)
        self.assertNotIn("세 시간 전 오래된 메시지", texts)
        self.assertNotIn("   ", texts)
        self.assertNotIn(hubbot_row, [item.get("id") for item in items])

        ids = [int(item["id"]) for item in items]
        self.assertEqual(ids, sorted(ids, reverse=True), "digest must be newest-first")

        by_text = {str(item.get("text")): item for item in items}
        legacy_item = by_text["인간이 봇에게 보낸 레거시 1:1 메시지"]
        self.assertEqual(legacy_item["room_id"], f"direct:{bot_a}")
        self.assertEqual(legacy_item["room_label"], "리서처")
        self.assertEqual(legacy_item["from_label"], "김대표")

        bot_reply = by_text["봇이 인간에게 회신한 1:1 메시지"]
        self.assertEqual(bot_reply["room_id"], f"direct:{bot_a}")
        self.assertEqual(bot_reply["from_label"], "리서처")

        peer_item = by_text["봇 대 봇 협업 메시지"]
        self.assertEqual(peer_item["room_id"], expected_peer_room)
        self.assertIn("리서처", peer_item["room_label"])
        self.assertIn("개발자", peer_item["room_label"])
        self.assertEqual(peer_item["from_label"], "리서처")

        for item in items:
            for label_key in ("room_label", "from_label"):
                label = str(item.get(label_key) or "")
                self.assertNotIn("direct:", label)
                self.assertNotIn("peer:", label)
                self.assertNotIn("-agent-", label)

    def test_per_room_cap_newest_first_redact_before_clip_and_raw_id_hygiene(self) -> None:
        human = self._create_peer("김대표", "human")
        bot_a = self._create_peer("리서처")
        bot_b = self._create_peer("개발자")
        # A peer whose alias looks like a raw agent code: it must never leak
        # into labels (the clean summary label is used instead).
        raw_alias_bot = self._create_peer(
            "OpenBot-Mac-agent-1234abcd", summary="테스트 봇"
        )

        # Five messages in one room: only the newest <=3 survive.
        for index in range(1, 6):
            self._insert_message(
                human,
                bot_a,
                f"cap-{index}",
                f"direct:{bot_a}",
                sent_at=_now_iso(-10 + index),
                from_alias="김대표",
            )
        # Another room's message must not be crowded out by the chatty room.
        self._insert_message(
            bot_b, human, "other-room-message", f"direct:{bot_b}", sent_at=_now_iso(-1)
        )
        # Chatty peer:* room (4 rows) also gets capped at 3.
        peer_room = f"peer:{min(bot_a, bot_b)}:{max(bot_a, bot_b)}"
        for index in range(1, 5):
            self._insert_message(
                bot_a if index % 2 else bot_b,
                bot_b if index % 2 else bot_a,
                f"peer-{index}",
                peer_room,
                sent_at=_now_iso(-5 + index),
            )

        # Secret placed at char 131 of a message: redaction must happen BEFORE
        # the 140-char clip so no prefix of the token can leak.
        secret_text = ("가" * 130) + TOKEN + "끝"
        self._insert_message(
            human, raw_alias_bot, secret_text, f"direct:{raw_alias_bot}", sent_at=_now_iso(-2)
        )
        # Newlines/tabs collapse to a single line.
        self._insert_message(
            raw_alias_bot,
            human,
            "첫줄\n둘째줄\t탭",
            f"direct:{raw_alias_bot}",
            sent_at=_now_iso(-1),
        )
        # Unknown peer id falls back to a friendly placeholder, never the raw id.
        unknown_peer = "mystery-peer-id-12345"
        unknown_room = f"peer:{min(bot_a, unknown_peer)}:{max(bot_a, unknown_peer)}"
        self._insert_message(
            unknown_peer, bot_a, "unknown-peer-message", unknown_room, sent_at=_now_iso(-1)
        )

        context = self._context()
        items = context["recent_cross_room_activity"]
        ids = [int(item["id"]) for item in items]
        self.assertEqual(ids, sorted(ids, reverse=True))

        by_text = {str(item.get("text")): item for item in items}
        direct_items = [item for item in items if item.get("room_id") == f"direct:{bot_a}"]
        self.assertEqual(len(direct_items), 3)
        direct_texts = {item["text"] for item in direct_items}
        self.assertEqual(direct_texts, {"cap-3", "cap-4", "cap-5"})
        self.assertIn("other-room-message", by_text)

        peer_items = [item for item in items if item.get("room_id") == peer_room]
        self.assertEqual(len(peer_items), 3)
        self.assertEqual({item["text"] for item in peer_items}, {"peer-2", "peer-3", "peer-4"})

        # Redaction before clipping: *** present, no token or prefix leaked.
        redacted_texts = [str(item.get("text") or "") for item in items]
        secret_items = [text for text in redacted_texts if text.startswith("가" * 130)]
        self.assertEqual(len(secret_items), 1, redacted_texts)
        redacted = secret_items[0]
        self.assertIn("***", redacted)
        self.assertNotIn(TOKEN, redacted)
        self.assertNotIn(TOKEN[:10], redacted)
        self.assertLessEqual(len(redacted), 140)

        # Single-line collapse + 140-char clip.
        self.assertIn("첫줄 둘째줄 탭", by_text)
        for item in items:
            text = str(item.get("text") or "")
            self.assertNotIn("\n", text)
            self.assertNotIn("\t", text)
            self.assertLessEqual(len(text), 140)

        # Raw-ID hygiene: no *-agent-<uuid> or raw peer ids in labels.
        all_labels = json.dumps(
            [[item.get("room_label"), item.get("from_label")] for item in items],
            ensure_ascii=False,
        )
        self.assertNotIn("-agent-", all_labels)
        self.assertNotIn(raw_alias_bot, all_labels)
        self.assertNotIn(unknown_peer, all_labels)
        self.assertIn("테스트 봇", all_labels)
        unknown_item = by_text["unknown-peer-message"]
        self.assertIn("알 수 없는 봇", unknown_item["from_label"])
        self.assertIn("알 수 없는 봇", unknown_item["room_label"])

    def test_56kb_budget_evicts_cross_room_before_recent_messages(self) -> None:
        human = self._create_peer("HeavyOwner", "human")
        bots = [
            self._create_peer(
                f"HeavyBot{i:02d}",
                summary="Heavy worker operating production deploys and incident triage checks. " * 3,
            )
            for i in range(20)
        ]
        long_text = "56KB 하드 상한 검증용 긴 운영 설명과 진행 메모입니다. " * 20

        # Saturate tasks (~14KB budget) with 12 long open tasks.
        for i in range(12):
            status, task_payload = self._req(
                "POST",
                "/api/tasks",
                {
                    "title": f"Heavy Ops Task {i:02d} " + "room-name-padding-" * 3,
                    "assignees": [bots[i % len(bots)]],
                    "status": "in_progress",
                    "description": f"업무#{i:02d} {long_text}",
                    "dispatch": False,
                },
            )
            self.assertEqual(status, 201, task_payload)
            task_id = task_payload["task"]["id"]
            updates = [
                {
                    "at": "2020-01-01T00:00:00.000Z",
                    "by": bots[i % len(bots)],
                    "kind": "note",
                    "text": f"업무#{i:02d} 진행 {j} {long_text}",
                }
                for j in range(2)
            ]
            self._sqlite_exec(
                "UPDATE tasks SET updates_json = ?, latest_update = ?, updated_at = ? WHERE id = ?",
                (
                    json.dumps(updates, ensure_ascii=False),
                    f"최신#{i:02d} {long_text}",
                    "2020-02-01T00:00:00.000Z",
                    task_id,
                ),
            )

        # Saturate memories (~6KB) and dossiers (~4KB).
        self._sqlite_exec("DELETE FROM hubbot_memories WHERE source_bot = 'hubbot-default'")
        for i in range(8):
            status, created = self._req(
                "POST",
                "/api/hubbot/memories",
                {
                    "title": f"Heavy memory {i:02d}",
                    "rule": f"메모리#{i:02d} {long_text}",
                    "kind": "rule",
                    "scope": "global",
                },
            )
            self.assertEqual(status, 201, created)
        for i in range(6):
            status, created = self._req(
                "POST",
                "/api/hubbot/memories",
                {
                    "title": f"Heavy dossier {i:02d}",
                    "rule": f"도시에#{i:02d} {long_text}",
                    "kind": "dossier" if i % 2 == 0 else "fact",
                    "scope": f"bot:heavy-{i:02d}",
                },
            )
            self.assertEqual(status, 201, created)

        # Saturate recent_messages (~7KB) with 24 long direct:hubbot messages.
        for i in range(24):
            self._insert_message(
                human if i % 2 == 0 else "hubbot",
                "hubbot" if i % 2 == 0 else human,
                f" heavy direct message {i:02d} " + long_text,
                "direct:hubbot",
                from_alias="HeavyOwner" if i % 2 == 0 else None,
            )

        approval_ids: list[int] = []
        status, context = self._req("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        bytes_now = _json_bytes(context)
        # Cross-room digest is empty before any cross-room activity exists.
        self.assertEqual(context.get("recent_cross_room_activity"), [], bytes_now)
        self.assertLess(bytes_now, 56_000, f"base fixture already over budget: {bytes_now}B")

        # Tune the non-cross-room payload into [54_200, 55_500] by adding
        # pending approvals (each adds ~1.2KB of clipped Korean title/summary)
        # so the cross-room digest (capped ~4.5KB) can push the total over 56KB.
        attempt = 0
        while bytes_now < 54_200 and attempt < 20:
            status, approval = self._req(
                "POST",
                "/api/approvals",
                {
                    "requester_id": bots[attempt % len(bots)],
                    "title": f"승인제목{attempt:02d} " + "나" * 100,
                    "summary": f"승인요약{attempt:02d} " + "가" * 300,
                },
            )
            self.assertEqual(status, 201, approval)
            approval_ids.append(int(approval["approval"]["id"]))
            attempt += 1
            status, context = self._req("GET", "/api/hubbot/internal/context")
            self.assertEqual(status, 200, context)
            bytes_now = _json_bytes(context)
            self.assertLess(bytes_now, 56_000, f"approval overshoot past 56KB: {bytes_now}B")
            while bytes_now > 55_500 and approval_ids:
                # Shrink the newest approval summary so the payload stays in the
                # safe pre-overflow window.
                last_id = approval_ids[-1]
                row = self._sqlite_one("SELECT summary FROM human_approvals WHERE id = ?", (last_id,))
                if not row or not row[0]:
                    break
                shrink_chars = max(1, (bytes_now - 54_800 + 2) // 3)
                new_summary = row[0][:-shrink_chars] if shrink_chars < len(row[0]) else ""
                self._sqlite_exec(
                    "UPDATE human_approvals SET summary = ? WHERE id = ?",
                    (new_summary, last_id),
                )
                status, context = self._req("GET", "/api/hubbot/internal/context")
                self.assertEqual(status, 200, context)
                bytes_now = _json_bytes(context)
        self.assertGreaterEqual(bytes_now, 54_200, f"could not reach target window: {bytes_now}B")

        baseline_recent = context.get("recent_messages")
        self.assertIsInstance(baseline_recent, list)
        self.assertGreater(len(baseline_recent), 6, "recent_messages must be populated above floor")

        # Insert 3 messages into each of 6 peer:* rooms (newest activity only;
        # peer rooms do not alter direct_rooms or recent_messages sections).
        for room_index in range(6):
            peer_a = bots[(room_index * 2) % len(bots)]
            peer_b = bots[(room_index * 2 + 1) % len(bots)]
            peer_room = f"peer:{min(peer_a, peer_b)}:{max(peer_a, peer_b)}"
            for msg_index in range(3):
                self._insert_message(
                    peer_a,
                    peer_b,
                    f"cross-room budget msg {room_index}-{msg_index} " + "타방활동" * 25,
                    peer_room,
                    sent_at=_now_iso(-room_index * 10 - msg_index),
                )

        status, over_context = self._req("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, over_context)
        over_bytes = _json_bytes(over_context)
        self.assertLessEqual(over_bytes, 56_000, f"internal/context over hard budget: {over_bytes}B")
        self.assertTrue(over_context.get("context_truncated"), "overflow must set context_truncated")
        # recent_messages preserved untouched by overflow trimming.
        self.assertEqual(over_context.get("recent_messages"), baseline_recent)
        over_cross = over_context.get("recent_cross_room_activity")
        self.assertIsInstance(over_cross, list)

        # Remove the tuner approvals to get back under budget: the cross-room
        # digest now fits in full, proving the overflow evicted it (not capped
        # elsewhere) while recent_messages stayed intact throughout.
        for approval_id in approval_ids:
            self._sqlite_exec("DELETE FROM human_approvals WHERE id = ?", (approval_id,))
        status, under_context = self._req("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, under_context)
        under_bytes = _json_bytes(under_context)
        self.assertLess(under_bytes, 56_000, f"under-budget fixture still over: {under_bytes}B")
        self.assertFalse(under_context.get("context_truncated"))
        under_cross = under_context.get("recent_cross_room_activity")
        self.assertIsInstance(under_cross, list)
        self.assertGreater(len(under_cross), 0, "cross-room activity should exist in fixture")
        self.assertLess(
            len(over_cross),
            len(under_cross),
            "overflow must evict recent_cross_room_activity before recent_messages",
        )
        self.assertEqual(under_context.get("recent_messages"), baseline_recent)


class PeerRoomsAndDeltaReadTests(CrossRoomVisibilityTestBase):
    def test_peer_rooms_listing_is_isolated_from_all_and_no_kind(self) -> None:
        human = self._create_peer("김대표", "human")
        bot_a = self._create_peer("리서처")
        bot_b = self._create_peer("개발자")

        # Seed a grp:* room and a direct:* room so the default lists are non-empty.
        status, _ = self._req(
            "POST",
            "/api/rooms",
            {"id": "grp:ops", "name": "운영방", "members": [bot_a, bot_b]},
        )
        self.assertEqual(status, 201)
        self._insert_message(human, bot_a, "인간의 1:1 메시지", f"direct:{bot_a}")

        # Bot↔bot message is canonicalized into a peer:* room.
        status, peer_sent = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_a, "to_id": bot_b, "text": "봇 대 봇 방 메시지"},
        )
        self.assertEqual(status, 201, peer_sent)
        peer_room = f"peer:{min(bot_a, bot_b)}:{max(bot_a, bot_b)}"
        self.assertEqual(peer_sent.get("room_id"), peer_room)

        status, peer_list = self._req("GET", "/api/rooms?kind=peer")
        self.assertEqual(status, 200, peer_list)
        peer_rooms = peer_list.get("rooms", [])
        self.assertEqual([room["id"] for room in peer_rooms], [peer_room], peer_rooms)
        room = peer_rooms[0]
        self.assertIn("리서처", room["name"])
        self.assertIn("개발자", room["name"])
        self.assertNotIn("-agent-", json.dumps(room, ensure_ascii=False))
        self.assertEqual(set(room["members"]), {bot_a, bot_b})

        status, no_kind = self._req("GET", "/api/rooms")
        self.assertEqual(status, 200, no_kind)
        status, kind_all = self._req("GET", "/api/rooms?kind=all")
        self.assertEqual(status, 200, kind_all)
        no_kind_ids = [r["id"] for r in no_kind.get("rooms", [])]
        all_ids = [r["id"] for r in kind_all.get("rooms", [])]
        self.assertEqual(no_kind_ids, all_ids, "no-kind and kind=all must stay identical")
        self.assertNotIn(peer_room, no_kind_ids, "peer:* must not leak into default room list")
        self.assertIn("grp:ops", no_kind_ids)

        status, peer_filtered = self._req("GET", "/api/rooms?kind=peer&q=" + urllib.parse.quote("리서처"))
        self.assertEqual(status, 200, peer_filtered)
        self.assertEqual({r["id"] for r in peer_filtered.get("rooms", [])}, {peer_room})
        status, peer_nomatch = self._req("GET", "/api/rooms?kind=peer&q=nomatchzzz")
        self.assertEqual(status, 200, peer_nomatch)
        self.assertEqual(peer_nomatch.get("rooms"), [])

    def test_room_messages_since_id_forward_cursor(self) -> None:
        human = self._create_peer("김대표", "human")
        bot = self._create_peer("리서처")
        room_id = f"direct:{bot}"
        encoded = urllib.parse.quote(room_id, safe="")
        first = self._insert_message(human, bot, "첫 번째", room_id, sent_at=_now_iso(-5))
        second = self._insert_message(bot, human, "두 번째", room_id, sent_at=_now_iso(-4))
        third = self._insert_message(human, bot, "세 번째", room_id, sent_at=_now_iso(-3))
        # Another room's newer message raises the global latest_id watermark.
        status, other = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human,
                "to_id": bot,
                "room_id": "grp:other",
                "text": "다른 방",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201, other)
        other_id = int(other["id"])
        latest_global = int(self._sqlite_one("SELECT MAX(id) FROM messages")[0])
        self.assertGreaterEqual(latest_global, other_id)

        status, delta = self._req("GET", f"/api/rooms/{encoded}/messages?limit=10&since_id={first}")
        self.assertEqual(status, 200, delta)
        self.assertEqual([m["id"] for m in delta["messages"]], [second, third], "ascending order")
        self.assertEqual(delta.get("next_since_id"), third)
        self.assertEqual(delta.get("latest_id"), latest_global)
        self.assertFalse(delta.get("has_more"))

        status, paged = self._req("GET", f"/api/rooms/{encoded}/messages?limit=1&since_id={first}")
        self.assertEqual(status, 200, paged)
        self.assertEqual([m["id"] for m in paged["messages"]], [second])
        self.assertTrue(paged.get("has_more"))
        self.assertEqual(paged.get("next_since_id"), second)

        status, empty = self._req("GET", f"/api/rooms/{encoded}/messages?limit=10&since_id={third}")
        self.assertEqual(status, 200, empty)
        self.assertEqual(empty["messages"], [])
        self.assertEqual(empty.get("next_since_id"), third)
        self.assertFalse(empty.get("has_more"))

        # Legacy newest-first page (no since_id) stays unchanged.
        status, legacy_page = self._req("GET", f"/api/rooms/{encoded}/messages?limit=10")
        self.assertEqual(status, 200, legacy_page)
        self.assertEqual([m["id"] for m in legacy_page["messages"]], [third, second, first])
        self.assertEqual(legacy_page.get("next_before_id"), first)
        self.assertNotIn("next_since_id", legacy_page)

        # Validation: invalid cursors and combined before+since are rejected.
        for query in ("since_id=-1", "since_id=abc", f"since_id=1&before_id=5"):
            status, err = self._req("GET", f"/api/rooms/{encoded}/messages?{query}")
            self.assertEqual(status, 400, (query, err))

    def test_bot_to_human_direct_message_triggers_rust_outreach_clear(self) -> None:
        human = self._create_peer("김대표", "human")
        bot = self._create_peer("리서처")
        self.mock_rust.clear()

        # Human→bot direct message must NOT clear outreach suppression.
        status, _ = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human,
                "to_id": bot,
                "room_id": f"direct:{bot}",
                "text": "인간이 먼저 보낸 DM",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201)
        time.sleep(0.2)
        self.assertEqual(self.mock_rust.snapshot(), [])

        # Bot→human reply in its own direct:<bot> room clears the dedup window.
        status, sent = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot,
                "to_id": human,
                "room_id": f"direct:{bot}",
                "text": "봇이 대표님께 직접 회신",
            },
        )
        self.assertEqual(status, 201, sent)
        calls = _wait_for(
            lambda: [
                req
                for req in self.mock_rust.snapshot()
                if req["method"] == "POST" and req["path"] == "/internal/outreach/clear"
            ],
            timeout=5.0,
            description="rust outreach clear call",
        )
        self.assertEqual(len(calls), 1, calls)
        call = calls[0]
        self.assertEqual(call["body"], {"target_id": bot})
        self.assertEqual(call["headers"].get("authorization"), f"Bearer {TOKEN}")

        # A bot message to a human in a group room must NOT trigger the clear.
        status, _ = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot,
                "to_id": human,
                "room_id": "grp:ops",
                "text": "그룹방 메시지",
            },
        )
        self.assertEqual(status, 201)
        time.sleep(0.25)
        self.assertEqual(
            len([
                req
                for req in self.mock_rust.snapshot()
                if req["path"] == "/internal/outreach/clear"
            ]),
            1,
        )


if __name__ == "__main__":
    unittest.main()
