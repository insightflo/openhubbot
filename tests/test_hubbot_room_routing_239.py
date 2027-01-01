from __future__ import annotations

import json
import os
import shutil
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

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-room-routing-239-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class RustSidecarStub:
    """Records POST bodies for /internal/bot-report; supports fallback toggle."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.posts: list[tuple[str, dict]] = []
        outer = self
        port = _free_port()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # noqa: N802
                return

            def _json(self, status: int, payload: dict) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    body = {}
                path = urllib.parse.urlsplit(self.path).path
                with outer.lock:
                    outer.posts.append((path, body))
                if path == "/internal/bot-report":
                    if "FALLBACK" in str(body.get("text") or ""):
                        # Explicit typed G1-B 503 rejection proves the sidecar
                        # did not stage the report (untyped 500/502 stays in
                        # durable `unknown` reconciliation instead of raw relay).
                        self._json(
                            503,
                            {
                                "ok": False,
                                "accepted": False,
                                "staged": False,
                                "status": "rejected",
                                "reason": "forced_rust_rejection",
                                "digested": False,
                            },
                        )
                    else:
                        self._json(200, {"ok": True, "digested": True})
                    return
                self._json(200, {"ok": True})

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.base_url = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def bot_reports(self) -> list[dict]:
        with self.lock:
            return [body for path, body in self.posts if path == "/internal/bot-report"]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class HubBotRoomRouting239Tests(unittest.TestCase):
    def setUp(self) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise unittest.SkipTest("bun is required for live broker tests")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.stub = RustSidecarStub()
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_RUNTIME": "rust",
                "HUBBOT_RUST_URL": self.stub.base_url,
                "HUBBOT_RUST_TIMEOUT_MS": "3000",
                "HUBBOT_INPUT_COALESCE_MS": "0",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "PEERS_UNANSWERED_THRESHOLD_MS": "600000",
            }
        )
        for key in ("HUBBOT_PROVIDER", "HUBBOT_AUTH_TYPE", "HUBBOT_MODEL", "HUBBOT_BASE_URL", "HUBBOT_API_KEY"):
            env.pop(key, None)
        self.env = env
        self.proc = subprocess.Popen(
            [bun, str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        self._stop()
        raise RuntimeError("Broker failed to start in time")

    def tearDown(self) -> None:
        self._stop()
        self.stub.close()
        self.tmp.cleanup()

    def _stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2.0)

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, payload

    def _sql(self, sql: str, params: tuple = ()) -> list[tuple]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            rows = conn.execute(sql, params).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    def _create_human(self, alias: str = "Operator") -> str:
        status, human = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "role": "human", "summary": f"{alias} human"},
        )
        self.assertEqual(status, 201, human)
        return str(human["id"])

    def _create_bot(self, alias: str, pid: int) -> str:
        status, reg = self._req(
            "POST",
            "/register",
            {
                "pid": pid,
                "cwd": "/tmp",
                "git_root": None,
                "tty": None,
                "summary": alias,
                "logical_name": alias,
            },
        )
        self.assertEqual(status, 200, reg)
        return str(reg["id"])

    def _messages(self, room_id: str) -> list[dict]:
        status, payload = self._req(
            "GET",
            f"/api/messages?room_id={urllib.parse.quote(room_id, safe='')}&limit=200",
        )
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def _seed_message(
        self,
        *,
        from_id: str,
        to_id: str,
        room_id: str | None,
        text: str,
        sent_at: str | None = None,
        source_room_id: str | None = None,
        replied_at: str | None = None,
        from_kind: str = "peer",
        delivered: int = 1,
    ) -> int:
        ts = sent_at or _iso(datetime.now(timezone.utc))
        self._sql(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, "
            "attachments, room_id, source_room_id, replied_at) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?)",
            (from_id, to_id, text, ts, delivered, None, from_kind, room_id, source_room_id, replied_at),
        )
        return int(self._sql("SELECT MAX(id) FROM messages")[0][0])

    def _make_task(self, bot_id: str, human_id: str, title: str = "룸 라우팅 업무") -> tuple[int, str]:
        status, anchor = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human_id,
                "to_id": bot_id,
                "room_id": f"direct:{bot_id}",
                "text": "이 대화를 별도 업무로 분리해 주세요",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201, anchor)
        anchor_id = int(anchor["id"])
        self._req("POST", "/poll-messages", {"id": bot_id})
        status, res = self._req(
            "POST",
            "/api/tasks/split-from-room",
            {
                "source_room_id": f"direct:{bot_id}",
                "title": title,
                "context_mode": "from_message",
                "anchor_message_id": anchor_id,
                "assignees": [bot_id],
                "notify_bots": False,
                "post_source_notice": False,
                "from_id": human_id,
            },
        )
        self.assertEqual(status, 201, res)
        task_id = int(res["task"]["id"])
        return task_id, f"task:{task_id}"

    def _poll_until(self, predicate, timeout: float = 6.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.05)
        return predicate()

    # (a) POST /api/messages persists source_room_id and rejects task:999999
    def test_a_post_messages_persists_valid_and_rejects_nonexistent_task_origin(self) -> None:
        human_id = self._create_human("OriginHuman")
        bot_a = self._create_bot("OriginBotA", pid=6101)
        bot_b = self._create_bot("OriginBotB", pid=6102)
        task_id, task_room = self._make_task(bot_a, human_id, "출처 검증 업무")

        status, posted = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": "hubbot",
                "to_id": bot_a,
                "room_id": f"direct:{bot_a}",
                "text": "유효한 출처 업무 메시지",
                "source_room_id": task_room,
            },
        )
        self.assertEqual(status, 201, posted)
        row = self._sql("SELECT source_room_id FROM messages WHERE id = ?", (int(posted["id"]),))[0]
        self.assertEqual(row[0], task_room)

        status, bad = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": "hubbot",
                "to_id": bot_a,
                "room_id": f"direct:{bot_a}",
                "text": "존재하지 않는 출처 업무 메시지",
                "source_room_id": "task:999999",
            },
        )
        self.assertEqual(status, 201, bad)
        row = self._sql("SELECT source_room_id FROM messages WHERE id = ?", (int(bad["id"]),))[0]
        self.assertIsNone(row[0])

        # Multi-target path persists provenance while keeping room_id NULL unchanged.
        status, multi = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": "hubbot",
                "to_ids": [bot_a, bot_b],
                "room_id": None,
                "text": "멀티타깃 출처 메시지",
                "source_room_id": task_room,
            },
        )
        self.assertEqual(status, 201, multi)
        sent_ids = [int(item["id"]) for item in multi.get("sent") or []]
        self.assertEqual(len(sent_ids), 2, multi)
        for msg_id in sent_ids:
            room, source = self._sql("SELECT room_id, source_room_id FROM messages WHERE id = ?", (msg_id,))[0]
            self.assertIsNone(room)
            self.assertEqual(source, task_room)

    # (b) Recovered origin reaches /internal/bot-report AND Bun fallback relay (>120s later)
    def test_b_bot_reply_recovers_origin_into_rust_report_and_bun_fallback_relay(self) -> None:
        human_id = self._create_human("FallbackHuman")
        bot_id = self._create_bot("FallbackBot", pid=6103)
        _task_id, task_room = self._make_task(bot_id, human_id, "응답 출처 복구 업무")
        self._req("POST", "/api/messages/read", {"peer_id": "dashboard"})

        old_ts = _iso(datetime.now(timezone.utc) - timedelta(minutes=10))
        outreach_id = self._seed_message(
            from_id="hubbot",
            to_id=bot_id,
            room_id=f"direct:{bot_id}",
            text="업무 진행상황 보고해 주세요",
            sent_at=old_ts,
            source_room_id=task_room,
            delivered=0,
        )
        self.assertGreater(time.time() - 120, 0)

        status, report = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "RUST 보고: 작업 완료했습니다."},
        )
        self.assertEqual(status, 201, report)
        self.assertEqual(report.get("accepted_as"), "bot_report", report)
        self.assertEqual(int(report["id"]) > 0, True)
        reply_row = self._sql("SELECT source_room_id, reply_to_id FROM messages WHERE id = ?", (int(report["id"]),))[0]
        self.assertEqual(reply_row[0], task_room)
        self.assertEqual(int(reply_row[1]), outreach_id)

        rust_body = self._poll_until(
            lambda: next(
                (b for b in self.stub.bot_reports() if "RUST 보고" in str(b.get("text") or "")),
                None,
            )
        )
        self.assertIsNotNone(rust_body, self.stub.bot_reports())
        self.assertEqual(rust_body.get("origin_room_id"), task_room)
        self.assertIs(rust_body.get("origin_room_resolved"), True)
        # Rust digested=true -> no raw Bun relay.
        self.assertFalse(
            any("RUST 보고" in str(m.get("text") or "") and "보고 도착" in str(m.get("text") or "")
                for m in self._messages(task_room)),
        )

        # Bun fallback path (typed G1-B rust 503 rejection) after >120s still relays into the recovered task room.
        fallback_outreach = self._seed_message(
            from_id="hubbot",
            to_id=bot_id,
            room_id=f"direct:{bot_id}",
            text="두 번째 업무 진행상황 보고해 주세요",
            sent_at=_iso(datetime.now(timezone.utc) - timedelta(minutes=20)),
            source_room_id=task_room,
        )
        status, report2 = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "FALLBACK 보고: 두 번째 완료."},
        )
        self.assertEqual(status, 201, report2)
        self.assertEqual(report2.get("accepted_as"), "bot_report", report2)
        self.assertGreater(fallback_outreach, 0)
        relay = self._poll_until(
            lambda: next(
                (m for m in self._messages(task_room)
                 if "보고 도착" in str(m.get("text") or "") and "FALLBACK 보고" in str(m.get("text") or "")),
                None,
            )
        )
        self.assertIsNotNone(relay, self._messages(task_room))
        self.assertEqual(relay.get("room_id"), task_room)

    # (c) Foreign/cross-bot reply_to_id returns null, never steals room or latest outreach
    def test_c_foreign_reply_to_id_returns_null_and_does_not_fall_through(self) -> None:
        human_id = self._create_human("ForeignHuman")
        bot_a = self._create_bot("ForeignBotA", pid=6104)
        bot_b = self._create_bot("ForeignBotB", pid=6105)
        _task_id, task_room = self._make_task(bot_a, human_id, "외부 봇 업무")
        _task_b_id, task_b_room = self._make_task(bot_b, human_id, "다른 봇 업무")

        foreign_outreach = self._seed_message(
            from_id="hubbot",
            to_id=bot_a,
            room_id=f"direct:{bot_a}",
            text="A 봇에게 보낸 출처 메시지",
            source_room_id=task_room,
        )
        # bot_b has its own latest outreach; quoting bot_a's message must not fall through to it.
        self._seed_message(
            from_id="hubbot",
            to_id=bot_b,
            room_id=f"direct:{bot_b}",
            text="B 봇에게 보낸 최신 메시지",
            source_room_id=task_b_room,
        )
        status, payload = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_b,
                "to_id": "hubbot",
                "text": "FOREIGN 보고: 남의 메시지를 인용했습니다.",
                "reply_to_id": foreign_outreach,
            },
        )
        # No matching outreach for bot_b -> proactive fallback, with null recovered origin.
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_proactive_report", payload)
        row = self._sql("SELECT source_room_id, reply_to_id FROM messages WHERE id = ?", (int(payload["id"]),))[0]
        self.assertIsNone(row[0])
        self.assertIsNone(row[1])
        rust_body = self._poll_until(
            lambda: next(
                (b for b in self.stub.bot_reports() if "FOREIGN 보고" in str(b.get("text") or "")),
                None,
            )
        )
        self.assertIsNotNone(rust_body, self.stub.bot_reports())
        self.assertIsNone(rust_body.get("origin_room_id"))
        self.assertIs(rust_body.get("origin_room_resolved"), True)

    # (d) Latest outreach with NULL source_room_id does NOT fall back to older task:*
    def test_d_latest_outreach_without_source_room_does_not_fall_back_to_older_task(self) -> None:
        human_id = self._create_human("LatestHuman")
        bot_id = self._create_bot("LatestNullBot", pid=6106)
        _task_id, task_room = self._make_task(bot_id, human_id, "최신 출처 없음 업무")

        self._seed_message(
            from_id="hubbot",
            to_id=bot_id,
            room_id=f"direct:{bot_id}",
            text="오래된 업무 출처 메시지",
            sent_at=_iso(datetime.now(timezone.utc) - timedelta(minutes=30)),
            source_room_id=task_room,
        )
        self._seed_message(
            from_id="hubbot",
            to_id=bot_id,
            room_id=f"direct:{bot_id}",
            text="최신 일반 1:1 메시지",
            sent_at=_iso(datetime.now(timezone.utc) - timedelta(minutes=10)),
            source_room_id=None,
        )
        status, payload = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "NULLSOURCE 보고: 최신 메시지에 응답합니다."},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_report", payload)
        row = self._sql("SELECT source_room_id FROM messages WHERE id = ?", (int(payload["id"]),))[0]
        self.assertIsNone(row[0])
        rust_body = self._poll_until(
            lambda: next(
                (b for b in self.stub.bot_reports() if "NULLSOURCE 보고" in str(b.get("text") or "")),
                None,
            )
        )
        self.assertIsNotNone(rust_body, self.stub.bot_reports())
        self.assertIsNone(rust_body.get("origin_room_id"))

    # (e) Schedule reply matching preserved: bot reply row never stores direct:hubbot
    def test_e_schedule_reply_matching_preserved_and_no_direct_hubbot_on_row(self) -> None:
        bot_id = self._create_bot("ScheduleBot", pid=6107)
        now = datetime.now(timezone.utc)
        due = _iso(now - timedelta(minutes=5))
        status, sched = self._req(
            "POST",
            "/api/schedules",
            {
                "bot_id": bot_id,
                "theme": "룸 라우팅 일정",
                "title": "일정 보고 검증",
                "why": "일정 답장 매칭 유지 확인",
                "details": "상세",
                "scheduled_at": due,
                "duration_min": 60,
            },
        )
        self.assertEqual(status, 201, sched)
        schedule_id = int(sched["schedule"]["id"])
        status, sweep = self._req("POST", "/api/schedules/wakeup-sweep", {"now": _iso(now)})
        self.assertEqual(status, 200, sweep)
        wake = next((w for w in sweep.get("woken") or [] if int(w["schedule_id"]) == schedule_id), None)
        self.assertIsNotNone(wake, sweep)
        wake_id = int(wake["message_id"])

        status, payload = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": f"일정 완료 보고 (#{schedule_id})"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_report", payload)
        row = self._sql(
            "SELECT source_room_id, reply_to_id, reply_to_inferred FROM messages WHERE id = ?",
            (int(payload["id"]),),
        )[0]
        self.assertIsNone(row[0])
        self.assertEqual(int(row[1]), wake_id)
        self.assertEqual(int(row[2]), 1)
        sched_row = self._sql(
            "SELECT last_wakeup_reply_message_id FROM bot_schedules WHERE id = ?",
            (schedule_id,),
        )
        if sched_row and sched_row[0][0] is not None:
            self.assertEqual(int(sched_row[0][0]), int(payload["id"]))

    # (f) Narrow split back-fill
    def test_f_narrow_split_backfill_updates_only_matching_unanswered_recent_rows(self) -> None:
        human_id = self._create_human("SplitHuman")
        bot_a = self._create_bot("SplitBotA", pid=6108)
        bot_b = self._create_bot("SplitBotB", pid=6109)
        bot_c = self._create_bot("SplitBotC", pid=6110)

        status, anchor = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human_id,
                "to_id": bot_a,
                "room_id": f"direct:{bot_a}",
                "text": "분할 기준 메시지",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201, anchor)
        anchor_id = int(anchor["id"])

        source_room = f"direct:{bot_a}"
        matched = self._seed_message(
            from_id="hubbot", to_id=bot_a, room_id=source_room, text="매칭되어야 하는 행",
            source_room_id=source_room, replied_at=None,
        )
        replied = self._seed_message(
            from_id="hubbot", to_id=bot_a, room_id=source_room, text="이미 답장된 행",
            source_room_id=source_room, replied_at=_iso(datetime.now(timezone.utc)),
        )
        old = self._seed_message(
            from_id="hubbot", to_id=bot_a, room_id=source_room, text="오래된 행",
            sent_at=_iso(datetime.now(timezone.utc) - timedelta(minutes=30)),
            source_room_id=source_room, replied_at=None,
        )
        wrong_assignee = self._seed_message(
            from_id="hubbot", to_id=bot_b, room_id=f"direct:{bot_b}", text="다른 담당자 행",
            source_room_id=source_room, replied_at=None,
        )
        null_source = self._seed_message(
            from_id="hubbot", to_id=bot_a, room_id=source_room, text="출처 없는 행",
            source_room_id=None, replied_at=None,
        )
        system_row = self._seed_message(
            from_id="hubbot", to_id=bot_a, room_id=source_room, text="시스템 행",
            source_room_id=source_room, replied_at=None, from_kind="system",
        )

        status, res = self._req(
            "POST",
            "/api/tasks/split-from-room",
            {
                "source_room_id": source_room,
                "title": "좁은 백필 업무",
                "context_mode": "recent",
                "recent_count": 5,
                "assignees": [bot_a],
                "notify_bots": False,
                "post_source_notice": False,
                "from_id": human_id,
            },
        )
        self.assertEqual(status, 201, res)
        task_room = f"task:{int(res['task']['id'])}"
        self.assertGreater(matched, anchor_id)

        def src(msg_id: int):
            return self._sql("SELECT source_room_id FROM messages WHERE id = ?", (msg_id,))[0][0]

        self.assertEqual(src(matched), task_room)
        self.assertEqual(src(replied), source_room)
        self.assertEqual(src(old), source_room)
        self.assertEqual(src(wrong_assignee), source_room)
        self.assertIsNone(src(null_source))
        self.assertEqual(src(system_row), source_room)

        # context_mode=none skips back-fill entirely.
        status, anchor_b = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human_id,
                "to_id": bot_b,
                "room_id": f"direct:{bot_b}",
                "text": "none 컨텍스트 기준 메시지",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201, anchor_b)
        b_source = f"direct:{bot_b}"
        pending_b = self._seed_message(
            from_id="hubbot", to_id=bot_b, room_id=b_source, text="none 모드에서 유지",
            source_room_id=b_source, replied_at=None,
        )
        status, res_none = self._req(
            "POST",
            "/api/tasks/split-from-room",
            {
                "source_room_id": b_source,
                "title": "none 모드 업무",
                "context_mode": "none",
                "assignees": [bot_b],
                "notify_bots": False,
                "post_source_notice": False,
                "from_id": human_id,
            },
        )
        self.assertEqual(status, 201, res_none)
        self.assertEqual(src(pending_b), b_source)
        self.assertTrue(bot_c)

    # (g) Bot -> human reply not hijacked by old open task after fresh HubBot outreach
    def test_g_bot_to_human_reply_not_hijacked_by_old_task_after_fresh_outreach(self) -> None:
        human_id = self._create_human("HijackHuman")
        bot_id = self._create_bot("HijackBot", pid=6111)
        status, anchor = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human_id,
                "to_id": bot_id,
                "room_id": f"direct:{bot_id}",
                "text": "낡은 업무 대화 기준 메시지",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201, anchor)
        anchor_id = int(anchor["id"])
        self._req("POST", "/poll-messages", {"id": bot_id})
        status, res = self._req(
            "POST",
            "/api/tasks/split-from-room",
            {
                "source_room_id": f"direct:{bot_id}",
                "title": "낡은 열린 업무",
                "context_mode": "from_message",
                "anchor_message_id": anchor_id,
                "assignees": [bot_id],
                "notify_bots": False,
                "post_source_notice": False,
                "from_id": human_id,
            },
        )
        self.assertEqual(status, 201, res)
        task_room = f"task:{int(res['task']['id'])}"

        # Fresh non-system HubBot outreach in the bot's DM after the split anchor.
        status, fresh = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": "hubbot",
                "to_id": bot_id,
                "room_id": f"direct:{bot_id}",
                "text": "새로운 1:1 허브봇 아웃리치",
            },
        )
        self.assertEqual(status, 201, fresh)

        status, reply = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": human_id,
                "room_id": f"direct:{bot_id}",
                "reply_to_id": anchor_id,
                "text": "사람에게 보내는 일반 답장입니다.",
            },
        )
        self.assertEqual(status, 201, reply)
        self.assertEqual(reply.get("room_id"), f"direct:{bot_id}")
        task_msgs = self._messages(task_room)
        self.assertNotIn(int(reply["id"]), [int(m["id"]) for m in task_msgs])
        direct_msgs = self._messages(f"direct:{bot_id}")
        self.assertIn(int(reply["id"]), [int(m["id"]) for m in direct_msgs])


    # (h) Two unquoted replies inherit the outreach origin; the third does not
    def test_h_two_unquoted_replies_inherit_task_origin_and_third_does_not(self) -> None:
        human_id = self._create_human("TwoReplyHuman")
        bot_id = self._create_bot("TwoReplyBot", pid=6112)
        _task_id, task_room = self._make_task(bot_id, human_id, "두 번 답장 업무")
        outreach_id = self._seed_message(
            from_id="hubbot",
            to_id=bot_id,
            room_id=f"direct:{bot_id}",
            text="두 번까지 답장해 주세요",
            source_room_id=task_room,
            delivered=0,
        )

        status, first = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "확인하겠습니다"},
        )
        self.assertEqual(status, 201, first)
        self.assertEqual(first.get("accepted_as"), "bot_report", first)
        first_row = self._sql(
            "SELECT source_room_id, reply_to_id, reply_to_inferred FROM messages WHERE id = ?",
            (int(first["id"]),),
        )[0]
        self.assertEqual(first_row[0], task_room)
        self.assertEqual(int(first_row[1]), outreach_id)
        self.assertEqual(int(first_row[2]), 1)

        # Second unquoted reply must still recover the same outreach origin
        # even though the first bot reply row now exists with a higher id.
        status, second = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "최종 결과입니다"},
        )
        self.assertEqual(status, 201, second)
        self.assertEqual(second.get("accepted_as"), "bot_report", second)
        second_row = self._sql(
            "SELECT source_room_id, reply_to_id, reply_to_inferred FROM messages WHERE id = ?",
            (int(second["id"]),),
        )[0]
        self.assertEqual(second_row[0], task_room)
        self.assertEqual(int(second_row[1]), outreach_id)
        self.assertEqual(int(second_row[2]), 1)

        # Third unquoted message after two replies must not inherit task:N.
        third_text = "세 번째 메시지는 출처를 물려받지 않습니다"
        status, third = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": third_text},
        )
        if status == 201:
            third_row = self._sql(
                "SELECT source_room_id FROM messages WHERE id = ?",
                (int(third["id"]),),
            )[0]
            self.assertIsNone(third_row[0])
            self.assertNotEqual(third_row[0], task_room)
        else:
            self.assertGreaterEqual(status, 400, third)
            rows = self._sql(
                "SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?",
                (bot_id, third_text),
            )
            self.assertEqual(int(rows[0][0]), 0)
        inheriting = self._sql(
            "SELECT COUNT(*) FROM messages WHERE from_id = ? AND source_room_id = ? AND id > ?",
            (bot_id, task_room, int(second["id"])),
        )
        self.assertEqual(int(inheriting[0][0]), 0)

    # (i) A newer schedule wake takes over so the reply is not tagged task:N
    def test_i_newer_schedule_wake_after_task_outreach_blocks_task_origin_and_correlates_reply(self) -> None:
        human_id = self._create_human("WakeOverrideHuman")
        bot_id = self._create_bot("WakeOverrideBot", pid=6113)
        _task_id, task_room = self._make_task(bot_id, human_id, "일정 깨우기 우선 업무")
        outreach_id = self._seed_message(
            from_id="hubbot",
            to_id=bot_id,
            room_id=f"direct:{bot_id}",
            text="업무 출처 아웃리치",
            source_room_id=task_room,
        )

        now = datetime.now(timezone.utc)
        status, sched = self._req(
            "POST",
            "/api/schedules",
            {
                "bot_id": bot_id,
                "theme": "일정 깨우기 우선 주제",
                "title": "일정 깨우기 응답 검증",
                "why": "새 일정 깨우기가 오래된 업무 출처를 덮어쓰는지 확인",
                "details": "상세",
                "scheduled_at": _iso(now - timedelta(minutes=5)),
                "duration_min": 60,
            },
        )
        self.assertEqual(status, 201, sched)
        schedule_id = int(sched["schedule"]["id"])

        status, sweep = self._req("POST", "/api/schedules/wakeup-sweep", {"now": _iso(now)})
        self.assertEqual(status, 200, sweep)
        wake = next((w for w in sweep.get("woken") or [] if int(w["schedule_id"]) == schedule_id), None)
        self.assertIsNotNone(wake, sweep)
        wake_id = int(wake["message_id"])
        self.assertGreater(wake_id, outreach_id)
        wake_row = self._sql(
            "SELECT from_id, to_id, room_id, from_kind FROM messages WHERE id = ?",
            (wake_id,),
        )[0]
        self.assertEqual(wake_row[0], "hubbot")
        self.assertEqual(wake_row[1], bot_id)
        self.assertEqual(wake_row[2], f"direct:{bot_id}")
        self.assertEqual(wake_row[3], "system")

        status, reply = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "일정 깨우기 확인했습니다"},
        )
        self.assertEqual(status, 201, reply)
        self.assertEqual(reply.get("accepted_as"), "bot_report", reply)
        reply_row = self._sql(
            "SELECT source_room_id, reply_to_id, reply_to_inferred FROM messages WHERE id = ?",
            (int(reply["id"]),),
        )[0]
        self.assertIsNone(reply_row[0])
        self.assertEqual(int(reply_row[1]), wake_id)
        self.assertEqual(int(reply_row[2]), 1)

        # Next sweep correlates the unquoted reply to the schedule wake.
        status, sweep2 = self._req(
            "POST",
            "/api/schedules/wakeup-sweep",
            {"now": _iso(datetime.now(timezone.utc))},
        )
        self.assertEqual(status, 200, sweep2)
        sched_row = self._sql(
            "SELECT last_wakeup_reply_message_id FROM bot_schedules WHERE id = ?",
            (schedule_id,),
        )
        self.assertTrue(sched_row and sched_row[0][0] is not None, sched_row)
        self.assertEqual(int(sched_row[0][0]), int(reply["id"]))

if __name__ == "__main__":
    unittest.main()
