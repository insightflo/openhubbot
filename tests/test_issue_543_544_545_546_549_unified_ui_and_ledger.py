"""Unified PR #542 Verification Suite: Issues #543, #544, #545, #546, #549.

Covers all backend invariants + real Headless Chrome CDP browser QA across all 5
Executive Home domains (Org / Business / Ops / Decisions / Undelivered) using
isolated synthetic SQLite fixtures (ZERO live data mutation):
  1. #543: Shared task inspector hoisted outside `#boardSpace[hidden]`, cache-miss
     `GET /api/tasks/:id` fallback, explicit error on 404, clean drilldown restore.
  2. #544: 100% read-only SQLite reconciliation in `broker/message_queues.ts`
     (`actionable_pending`, `offline_waiting`, `delivery_ack_unknown`,
     `resolved_or_informational`), preserving `staged != applied` and
     `ACK != work completed`, exact KPI <-> detail ID parity, zero DB mutation.
  3. #545: Deterministic `oldest_wait` identity & tie-breaker, exact target
     navigation (`openExecDecisionDetail` or exact `message_id` scroll+highlight),
     and already-resolved race handling with honest notice + overview re-aggregation.
  4. #546: Universal 0 / 1 / 2+ Click-to-Target Usability Gate across all 5 domains
     (0 -> disabled/honest empty, never rewritten to 'all'; 1 -> exact source item;
     2+ -> filtered list section focused/scrolled).
  5. #549: More Tools Inbox (`#ceoInboxBadge`), `#simplePendingPill`, `#moreToolsDot`,
     mobile menu, and command palette 1:1 `canonical_ceo_total` parity (`55 -> 0`),
     plus unread-only `respond` & uncapped server pagination totals in `/api/inbox`.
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
    def __init__(self, extra_env: dict[str, str] | None = None) -> None:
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
                "PEERS_BOT_DELIVERY_FRESH_GRACE_SEC": "120",
            }
        )
        if extra_env:
            env.update(extra_env)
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
                with urllib.request.urlopen(f"{self.base}/health", timeout=1.0) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("broker did not become healthy in time")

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

    def req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        headers = {
            "Authorization": f"Bearer {self.hub_token}",
            "Origin": self.base,
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            try:
                return err.code, json.loads(raw) if raw else {}
            except Exception:
                return err.code, {"raw": raw}

    def sql(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=10.0)
        con.row_factory = sqlite3.Row
        return con


def _seed_peer(con: sqlite3.Connection, pid: str, alias: str, role: str, status: str, now_s: str, *, activity: str = "idle", backend_status: str = "ok", backend_error: str | None = None) -> None:
    con.execute(
        """INSERT OR REPLACE INTO peers
           (id, pid, cwd, alias, role, kind, status, last_seen, registered_at, offline_since, backend_status, backend_error)
           VALUES (?, 0, '/tmp', ?, ?, 'peer', ?, ?, ?, ?, ?, ?)""",
        (pid, alias, role, status, now_s, now_s, None if status == "online" else now_s, backend_status, backend_error),
    )


class UnifiedPR542Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.broker = _LiveBroker()

    def tearDown(self) -> None:
        self.broker.close()

    def test_01_bot_delivery_read_only_reconciliation_and_parity(self) -> None:
        """Issue #544: Read-only reconciliation separates all 4 classes with zero DB mutation."""
        now = datetime.now(timezone.utc)
        now_s = _iso(now)
        human_id = "ceo-human"
        bot_online = "bot-online"
        bot_muse_off = "bot-muse0"
        bot_vui_off = "bot-vui"

        con = self.broker.sql()
        try:
            _seed_peer(con, human_id, "대표님", "human", "online", now_s)
            _seed_peer(con, bot_online, "도트", "worker", "online", now_s)
            _seed_peer(con, bot_muse_off, "뮤즈0", "worker", "offline", now_s)
            _seed_peer(con, bot_vui_off, "부이", "worker", "offline", now_s)

            # Task #320 (done) & Task #321 (in_progress)
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, created_at, updated_at, completed_at)
                   VALUES (320, '철회 완료 업무', 'done desc', 'done', ?, ?, 'normal', ?, ?, ?)""",
                (json.dumps([bot_online]), human_id, _iso(now - timedelta(hours=10)), _iso(now - timedelta(hours=5)), _iso(now - timedelta(hours=5))),
            )
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, created_at, updated_at)
                   VALUES (321, '진행 중 핵심 작업', 'open desc', 'in_progress', ?, ?, 'high', ?, ?)""",
                (json.dumps([bot_online]), human_id, _iso(now - timedelta(hours=4)), _iso(now - timedelta(hours=2))),
            )
            # Schedule #386 (done)
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, wakeup_count, created_at, updated_at)
                   VALUES (386, ?, '운영', '완료된 점검 일정', '점검', '', ?, 30, 'done', 3, ?, ?)""",
                (bot_online, _iso(now - timedelta(hours=8)), _iso(now - timedelta(hours=9)), _iso(now - timedelta(hours=6))),
            )

            def add_msg(from_id: str, to_id: str, text: str, mins_ago: float, *, room_id: str | None = None, delivered: int = 0, reply_to_id: int | None = None, trace: dict | None = None) -> int:
                cur = con.execute(
                    """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id, reply_to_id, trace_json)
                       VALUES (?, ?, ?, ?, ?, ?, 'peer', ?, ?, ?)""",
                    (
                        from_id, to_id, text, _iso(now - timedelta(minutes=mins_ago)), delivered,
                        from_id, room_id, reply_to_id, json.dumps(trace) if trace else None,
                    ),
                )
                return int(cur.lastrowid)

            # 1) Completed task #320 notice (authoritative task:320 room) -> resolved_or_informational
            m_done_task = add_msg(human_id, bot_online, "업무 #320 철회 및 후속 안내", 360, room_id="task:320")
            # 2) Completed schedule #386 with 3 repeated past wakes backed by authoritative
            #    bot_schedule_wake_attempts (matching schedule_id, bot_id, room_id, message_id)
            m_sched_wakes = []
            for i in (1, 2, 3):
                w_mins = 150 - i * 10
                mid = add_msg(
                    "hubbot",
                    bot_online,
                    f"⏰ [예약 일정 깨우기 · 일정 #386] 시도 {i}",
                    w_mins,
                    room_id=f"direct:{bot_online}",
                    trace={"schedule_id": 386},
                )
                con.execute(
                    """INSERT INTO bot_schedule_wake_attempts (schedule_id, bot_id, room_id, message_id, woken_at)
                       VALUES (386, ?, ?, ?, ?)""",
                    (bot_online, f"direct:{bot_online}", mid, _iso(now - timedelta(minutes=w_mins))),
                )
                m_sched_wakes.append(mid)
            # 3) Server-marked ephemeral informational notice (`delivery_state='ephemeral_pending'`) -> resolved_or_informational
            m_info_pr = add_msg("hubbot", bot_online, "[PR 머지 완료] #535 머지가 완료되었습니다.", 90, room_id=f"direct:{bot_online}")
            con.execute("UPDATE messages SET delivery_state = 'ephemeral_pending' WHERE id = ?", (m_info_pr,))
            # 4) Offline bots important security/decision/test & routine -> ALL offline_waiting (preserved!)
            m_off_sec = add_msg(human_id, bot_muse_off, "[보안 확인] 접근 권한 및 종결 결정 확인 요청", 200, room_id=f"direct:{bot_muse_off}")
            m_off_test = add_msg(human_id, bot_muse_off, "연결 테스트 메시지", 190, room_id=f"direct:{bot_muse_off}")
            m_off_vui = add_msg("hubbot", bot_vui_off, "부이 정기 루틴 안내", 120, room_id=f"direct:{bot_vui_off}")
            # 5) Fresh online message (< 120s grace) -> delivery_ack_unknown
            m_fresh = add_msg(human_id, bot_online, "방금 보낸 확인 요청입니다", 0.25, room_id=f"direct:{bot_online}")
            # 6) Online bot replied via reply_to_id while delivered stayed 0 -> delivery_ack_unknown (NOT delivered=1!)
            m_replied = add_msg(human_id, bot_online, "답장 확인용 요청", 45, room_id=f"direct:{bot_online}")
            add_msg(bot_online, human_id, "네, 확인하고 진행 중입니다!", 40, room_id=f"direct:{bot_online}", delivered=1, reply_to_id=m_replied)
            # 7) Online bot posted subsequent turn in same group room while delivered stayed 0 -> delivery_ack_unknown
            m_grp_turn = add_msg(human_id, bot_online, "그룹방 동기화 요청", 50, room_id="grp:ops-sync")
            add_msg(bot_online, human_id, "그룹방 확인했습니다.", 48, room_id="grp:ops-sync", delivered=1)
            # 8) Genuine actionable online pending requests -> actionable_pending
            m_act_open_task = add_msg(human_id, bot_online, "업무 #321 진행 결과 보고해 주세요", 60, room_id="task:321")
            m_act_critical = add_msg(human_id, bot_online, "[승인요청] 배포 전 최종 점검 확인 필요", 35, room_id=f"direct:{bot_online}")

            con.commit()
        finally:
            con.close()

        expected_by_class = {
            "actionable_pending": sorted([m_act_open_task, m_act_critical]),
            "offline_waiting": sorted([m_off_sec, m_off_test, m_off_vui]),
            "delivery_ack_unknown": sorted([m_fresh, m_replied, m_grp_turn]),
            "resolved_or_informational": sorted([m_done_task, *m_sched_wakes, m_info_pr]),
        }
        all_bot_ids = sorted(sum(expected_by_class.values(), []))

        st, q = self.broker.req("GET", "/api/queues/bot-delivery?limit=200")
        self.assertEqual(st, 200, q)
        self.assertEqual(q["total"], len(all_bot_ids))
        self.assertTrue(q["reconciliation"]["read_only"])
        self.assertEqual(q["online_bot_stuck_total"], len(expected_by_class["actionable_pending"]))
        self.assertEqual(q["offline_bot_queued_total"], len(expected_by_class["offline_waiting"]))

        for cls, exp_ids in expected_by_class.items():
            self.assertEqual(q["counts"][cls], len(exp_ids), f"count mismatch for {cls}: {q['counts']}")
            self.assertEqual(sorted(q["breakdown"][cls]["message_ids"]), exp_ids, f"ids mismatch for {cls}")
            st_f, q_f = self.broker.req("GET", f"/api/queues/bot-delivery?reconciliation_class={cls}&limit=200")
            self.assertEqual(st_f, 200, q_f)
            self.assertEqual(q_f["filtered_total"], len(exp_ids))
            self.assertEqual(sorted(q_f["ids"]), exp_ids)
            self.assertEqual(sorted(it["message_id"] for it in q_f["items"]), exp_ids)

        # Verify ACK != work completed wording on delivery_ack_unknown
        unk_items = [it for it in q["items"] if it["reconciliation_class"] == "delivery_ack_unknown"]
        for it in unk_items:
            self.assertIn("작업 완료 미확인", it["reconciliation_detail"], it)
            self.assertNotIn("작업 완료됨", it["reconciliation_detail"], it)

        # Verify Executive Overview KPI parity 1:1 with reconciled counts & IDs
        st_ov, ov = self.broker.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st_ov, 200, ov)
        ov_q = ov["kpis"]["queues"]
        self.assertEqual(ov_q["bot_delivery_total"], len(all_bot_ids))
        self.assertEqual(ov_q["bot_online_stuck_total"], len(expected_by_class["actionable_pending"]))
        self.assertEqual(ov_q["bot_actionable_pending_total"], len(expected_by_class["actionable_pending"]))
        self.assertEqual(ov_q["bot_offline_waiting_total"], len(expected_by_class["offline_waiting"]))
        self.assertEqual(ov_q["bot_delivery_ack_unknown_total"], len(expected_by_class["delivery_ack_unknown"]))
        self.assertEqual(ov_q["bot_resolved_or_informational_total"], len(expected_by_class["resolved_or_informational"]))
        for cls, exp_ids in expected_by_class.items():
            self.assertEqual(sorted(ov_q["bot_reconciliation_ids"][cls]), exp_ids)

        # Legacy API compatibility vs explicit actionable_pending triage separation:
        # - `?status=online_stuck` / `?status=online` preserves raw online undelivered compatibility
        #   (includes actionable_pending + delivery_ack_unknown + online resolved_or_informational).
        # - `?status=actionable_pending` and `?reconciliation_class=actionable_pending` strictly return ONLY actionable_pending.
        online_raw_expected = sorted(
            expected_by_class["actionable_pending"]
            + expected_by_class["delivery_ack_unknown"]
            + expected_by_class["resolved_or_informational"]
        )
        for legacy_alias in ("online_stuck", "online"):
            st_leg, body_leg = self.broker.req("GET", f"/api/queues/bot-delivery?status={legacy_alias}")
            self.assertEqual(st_leg, 200, body_leg)
            self.assertEqual(
                sorted(int(it["message_id"]) for it in body_leg["items"]),
                online_raw_expected,
                f"Legacy status={legacy_alias} must remain compatible with raw online undelivered consumers",
            )
            self.assertEqual(body_leg["online_bot_stuck_total"], len(expected_by_class["actionable_pending"]))
        st_act, body_act = self.broker.req("GET", "/api/queues/bot-delivery?status=actionable_pending")
        self.assertEqual(st_act, 200, body_act)
        self.assertEqual(
            sorted(int(it["message_id"]) for it in body_act["items"]),
            expected_by_class["actionable_pending"],
        )

        # Verify 100% READ-ONLY: ZERO rows mutated to delivered=1 or deleted!
        con = self.broker.sql()
        try:
            ph = ",".join("?" for _ in all_bot_ids)
            rows = con.execute(f"SELECT id, delivered, delivery_state FROM messages WHERE id IN ({ph})", all_bot_ids).fetchall()
            self.assertEqual(len(rows), len(all_bot_ids))
            for r in rows:
                self.assertEqual(int(r["delivered"]), 0, f"Message #{r['id']} was forged to delivered=1!")
        finally:
            con.close()

    def test_01b_provenance_negative_fixtures_zero_misclassification(self) -> None:
        """Issue #544 P0: Raw text/untrusted metadata/open task+closed schedule/other-bot schedule/multi-ref MUST NEVER misclassify as resolved."""
        now = datetime.now(timezone.utc)
        now_s = _iso(now)
        human_id = "ceo-prov"
        bot_a = "bot-alpha"
        bot_other = "bot-other"

        con = self.broker.sql()
        try:
            _seed_peer(con, human_id, "대표님", "human", "online", now_s)
            _seed_peer(con, bot_a, "알파", "worker", "online", now_s)
            _seed_peer(con, bot_other, "오더봇", "worker", "online", now_s)

            # Done task #320, open task #321
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, created_at, updated_at, completed_at)
                   VALUES (320, '과거 완료 업무', '', 'done', ?, ?, 'normal', ?, ?, ?)""",
                (json.dumps([bot_a]), human_id, _iso(now - timedelta(hours=20)), _iso(now - timedelta(hours=10)), _iso(now - timedelta(hours=10))),
            )
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, created_at, updated_at)
                   VALUES (321, '열린 핵심 업무', '', 'in_progress', ?, ?, 'high', ?, ?)""",
                (json.dumps([bot_a]), human_id, _iso(now - timedelta(hours=6)), _iso(now - timedelta(hours=2))),
            )
            # Closed schedule #386 for bot_a with NO linked open task (positive control ONLY with wake_attempt)
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (386, ?, '운영', '종료 일정 #386', '', '', ?, 30, 'done', NULL, ?, ?)""",
                (bot_a, _iso(now - timedelta(hours=8)), _iso(now - timedelta(hours=9)), _iso(now - timedelta(hours=6))),
            )
            # Closed schedule #387 for bot_a linked to OPEN task #321!
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (387, ?, '운영', '종료 일정 + 열린 업무 #321', '', '', ?, 30, 'done', 321, ?, ?)""",
                (bot_a, _iso(now - timedelta(hours=7)), _iso(now - timedelta(hours=8)), _iso(now - timedelta(hours=5))),
            )
            # Closed schedule #388 owned by ANOTHER bot (bot_other)!
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (388, ?, '운영', '타 봇 종료 일정 #388', '', '', ?, 30, 'done', NULL, ?, ?)""",
                (bot_other, _iso(now - timedelta(hours=7)), _iso(now - timedelta(hours=8)), _iso(now - timedelta(hours=5))),
            )
            # Closed schedule #389 for bot_a linked to DONE task #320 (used to test post-completion wake!)
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (389, ?, '운영', '완료 업무 #320 연결 종료 일정 #389', '', '', ?, 30, 'done', 320, ?, ?)""",
                (bot_a, _iso(now - timedelta(hours=11)), _iso(now - timedelta(hours=12)), _iso(now - timedelta(hours=10))),
            )

            def add_msg(text: str, mins_ago: float, *, room_id: str, trace: dict | None = None) -> int:
                cur = con.execute(
                    """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id, trace_json)
                       VALUES (?, ?, ?, ?, 0, ?, 'peer', ?, ?)""",
                    (
                        human_id, bot_a, text, _iso(now - timedelta(minutes=mins_ago)),
                        human_id, room_id, json.dumps(trace) if trace else None,
                    ),
                )
                return int(cur.lastrowid)

            # Negative Fixture 1a: New critical instruction citing past done task #320 in raw text (+ untrusted trace_json)
            m_cite_done_critical = add_msg(
                "[확인 필요] 지난 완료 업무 #320 참고해서 이번 배포 보안 점검 즉시 진행하세요",
                90,
                room_id=f"direct:{bot_a}",
                trace={"task_id": 320, "informational": True},
            )
            # Negative Fixture 1b: Plain new instruction citing past done task #320 in direct DM (NO authoritative room/link)
            m_cite_done_plain = add_msg(
                "지난 업무 #320 결과를 기반으로 신규 보고서 초안 작성해 주세요",
                85,
                room_id=f"direct:{bot_a}",
            )
            # Negative Fixture 1c: Untrusted trace_json schedule_id without bot_schedule_wake_attempts provenance
            m_untrusted_sched_trace = add_msg(
                "일정 #386 참고해서 후속 배포 준비해 주세요",
                82,
                room_id=f"direct:{bot_a}",
                trace={"schedule_id": 386},
            )
            # Negative Fixture 2: Active open task #321 + closed schedule #387 (even WITH real wake_attempt!)
            m_open_task_closed_sched = add_msg(
                "⏰ [예약 일정 깨우기 · 일정 #387] 업무 #321 점검",
                80,
                room_id=f"direct:{bot_a}",
            )
            con.execute(
                """INSERT INTO bot_schedule_wake_attempts (schedule_id, bot_id, room_id, message_id, woken_at)
                   VALUES (387, ?, ?, ?, ?)""",
                (bot_a, f"direct:{bot_a}", m_open_task_closed_sched, _iso(now - timedelta(minutes=80))),
            )
            # Negative Fixture 3a: Another bot's closed schedule #388 in schedule:388 room sent to bot_a
            m_other_bot_sched_room = add_msg(
                "일정 #388 깨우기 전달",
                75,
                room_id="schedule:388",
            )
            # Negative Fixture 3b: Mismatched bot_schedule_wake_attempts (schedule #388 owned by bot_other)
            m_other_bot_wake = add_msg(
                "⏰ [예약 일정 깨우기 · 일정 #388]",
                72,
                room_id=f"direct:{bot_a}",
            )
            con.execute(
                """INSERT INTO bot_schedule_wake_attempts (schedule_id, bot_id, room_id, message_id, woken_at)
                   VALUES (388, ?, ?, ?, ?)""",
                (bot_a, f"direct:{bot_a}", m_other_bot_wake, _iso(now - timedelta(minutes=72))),
            )
            # Negative Fixture 4a: Multi-ref inside authoritative task:320 room also referencing OPEN task #321
            m_multi_ref_open = add_msg(
                "업무 #320 마무리 및 후속 업무 #321 인계 내용입니다",
                70,
                room_id="task:320",
            )
            # Negative Fixture 4b: Multi-ref inside authoritative task:320 room also referencing UNKNOWN task #99999
            m_multi_ref_unknown = add_msg(
                "업무 #320 관련해서 미확인 업무 #99999 대조",
                68,
                room_id="task:320",
            )
            # Negative Fixture 4c: Post-completion follow-up ask inside task:320 sent AFTER completed_at (10h ago)
            m_post_done_followup = add_msg(
                "업무 #320 완료 후 회귀가 보이는데 다시 확인해 주세요",
                65,
                room_id="task:320",
            )
            # Negative Fixture 5a: Closed schedule:<id> room message WITHOUT bot_schedule_wake_attempts row!
            m_closed_sched_room_no_attempt = add_msg(
                "닫힌 일정 #386 방에 새로 들어온 후속 지시입니다",
                62,
                room_id="schedule:386",
            )
            # Negative Fixture 5b: bot_schedule_wake_attempts row with empty room_id="" (must NOT pass roomOk!)
            m_empty_room_wake_attempt = add_msg(
                "⏰ [예약 일정 깨우기 · 일정 #386] 빈 방 기록",
                61,
                room_id=f"direct:{bot_a}",
            )
            con.execute(
                """INSERT INTO bot_schedule_wake_attempts (schedule_id, bot_id, room_id, message_id, woken_at)
                   VALUES (386, ?, '', ?, ?)""",
                (bot_a, m_empty_room_wake_attempt, _iso(now - timedelta(minutes=61))),
            )
            # Negative Fixture 6a: Post-completion task+schedule follow-up (closed schedule #389 linked to done task #320,
            # sent AFTER task #320 completed_at — must NOT fall through into closed schedule branch!)
            m_post_done_task_sched = add_msg(
                "⏰ [예약 일정 깨우기 · 일정 #389] 완료 후 후속",
                60,
                room_id=f"direct:{bot_a}",
            )
            con.execute(
                """INSERT INTO bot_schedule_wake_attempts (schedule_id, bot_id, room_id, message_id, woken_at)
                   VALUES (389, ?, ?, ?, ?)""",
                (bot_a, f"direct:{bot_a}", m_post_done_task_sched, _iso(now - timedelta(minutes=60))),
            )
            # Negative Fixture 6b: Non-question message inside task:320 sent AFTER completed_at
            m_post_done_statement = add_msg(
                "업무 #320 완료 이후 추가 산출물 보완 내용 전달합니다",
                58,
                room_id="task:320",
            )
            # Negative Fixture 7a/7b: Free-text notice prefix WITHOUT server delivery_state='ephemeral_pending'
            m_notice_prefix_new_req = add_msg(
                "[공지] 내일 오전 9시 배포 체크리스트 정리 및 점검 반영",
                55,
                room_id=f"direct:{bot_a}",
            )
            m_merge_prefix_no_server_marker = add_msg(
                "[PR 머지 완료] #535 후속 점검 항목 공유",
                52,
                room_id=f"direct:{bot_a}",
            )
            # Positive control: exact tasks.source_message_id binding to closed task #320 (sent before completed_at)
            m_auth_source_link = add_msg(
                "업무 #320 초기 배정 안내",
                700,
                room_id=f"direct:{bot_a}",
            )
            con.execute("UPDATE tasks SET source_message_id = ? WHERE id = 320", (m_auth_source_link,))

            con.commit()
        finally:
            con.close()

        must_stay_actionable = sorted([
            m_cite_done_critical,
            m_cite_done_plain,
            m_untrusted_sched_trace,
            m_open_task_closed_sched,
            m_other_bot_sched_room,
            m_other_bot_wake,
            m_multi_ref_open,
            m_multi_ref_unknown,
            m_post_done_followup,
            m_closed_sched_room_no_attempt,
            m_empty_room_wake_attempt,
            m_post_done_task_sched,
            m_post_done_statement,
            m_notice_prefix_new_req,
            m_merge_prefix_no_server_marker,
        ])

        st, q = self.broker.req("GET", "/api/queues/bot-delivery?limit=200")
        self.assertEqual(st, 200, q)
        self.assertEqual(sorted(q["breakdown"]["actionable_pending"]["message_ids"]), must_stay_actionable, q["items"])
        self.assertEqual(sorted(q["breakdown"]["resolved_or_informational"]["message_ids"]), [m_auth_source_link], q["items"])
        self.assertEqual(q["counts"]["actionable_pending"], len(must_stay_actionable))
        self.assertEqual(q["counts"]["resolved_or_informational"], 1)

    def test_02_oldest_wait_deterministic_tie_breaker_ignores_resolved(self) -> None:
        """Issue #545: Deterministic tie-breaker & resolved-item exclusion in oldest_wait."""
        now = datetime.now(timezone.utc)
        now_s = _iso(now)
        tie_ts = _iso(now - timedelta(hours=3))
        older_resolved_ts = _iso(now - timedelta(hours=12))
        human_id = "ceo-tie"
        bot_id = "bot-tie"

        con = self.broker.sql()
        try:
            _seed_peer(con, human_id, "대표님", "human", "online", now_s)
            _seed_peer(con, bot_id, "도트", "worker", "online", now_s)
            # Completed task #320 with a 12h-old undelivered notice -> MUST NOT win oldest_wait!
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, created_at, updated_at, completed_at)
                   VALUES (320, '완료 업무', '', 'done', ?, ?, 'normal', ?, ?, ?)""",
                (json.dumps([bot_id]), human_id, older_resolved_ts, now_s, now_s),
            )
            con.execute(
                """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                   VALUES (?, ?, '업무 #320 종결 참고', ?, 0, '대표님', 'peer', 'task:320')""",
                (human_id, bot_id, older_resolved_ts),
            )
            # Three genuine candidates sharing IDENTICAL timestamp `tie_ts`:
            # 1) approval (`source_kind = 'approval'`)
            cur = con.execute(
                """INSERT INTO human_approvals (requester_id, requester_alias, target_human_id, title, summary, status, source_room_id, created_at)
                   VALUES (?, '도트', ?, '타이브레이커 승인 건', '동일 시각 승인', 'pending', ?, ?)""",
                (bot_id, human_id, f"direct:{bot_id}", tie_ts),
            )
            appr_id = int(cur.lastrowid)
            # 2) bot_delivery (`source_kind = 'bot_delivery'`)
            cur = con.execute(
                """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                   VALUES (?, ?, '동일 시각 봇 수행 요청', ?, 0, '대표님', 'peer', ?)""",
                (human_id, bot_id, tie_ts, f"direct:{bot_id}"),
            )
            bot_msg_id = int(cur.lastrowid)
            # 3) human_unread action (`source_kind = 'human_unread'`)
            con.execute(
                """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                   VALUES (?, ?, '[확인 필요] 동일 시각 대표 확인 요청', ?, 0, '도트', 'peer', ?)""",
                (bot_id, human_id, tie_ts, f"direct:{bot_id}"),
            )
            con.commit()
        finally:
            con.close()

        # Tie-breaker: source_kind ASC -> 'approval' < 'bot_delivery' < 'human_unread'
        for _ in range(2):
            st, ov = self.broker.req("GET", "/api/executive-overview?window=7d")
            self.assertEqual(st, 200, ov)
            ow = ov["operations"]["snapshot"]["oldest_wait"]
            self.assertIsNotNone(ow)
            self.assertEqual(ow["source_kind"], "approval")
            self.assertEqual(ow["source_id"], str(appr_id))
            self.assertEqual(ow["decision_id"], f"approval:{appr_id}")
            self.assertEqual(ow["approval_id"], appr_id)
            self.assertEqual(ow["at"], tie_ts)

        # Now resolve the approval -> deterministic tie-breaker MUST pick 'bot_delivery' next (not 'human_unread', not 12h-old resolved task!)
        con = self.broker.sql()
        try:
            con.execute("UPDATE human_approvals SET status = 'approved', decided_at = ? WHERE id = ?", (now_s, appr_id))
            con.commit()
        finally:
            con.close()

        st, ov2 = self.broker.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st, 200, ov2)
        ow2 = ov2["operations"]["snapshot"]["oldest_wait"]
        self.assertIsNotNone(ow2)
        self.assertEqual(ow2["source_kind"], "bot_delivery")
        self.assertEqual(ow2["message_id"], bot_msg_id)
        self.assertEqual(ow2["bot_id"], bot_id)
        self.assertEqual(ow2["at"], tie_ts)

    def test_03_inbox_55_to_0_and_uncapped_respond_totals(self) -> None:
        """Issue #549: Historical delivered=1 reports do not inflate respond/total_action; uncapped counts."""
        now = datetime.now(timezone.utc)
        now_s = _iso(now)
        human_id = "ceo-549"
        bot_id = "bot-549"

        con = self.broker.sql()
        try:
            _seed_peer(con, human_id, "대표님", "human", "online", now_s)
            _seed_peer(con, bot_id, "리포터", "worker", "online", now_s)

            # 60 historical already-delivered=1 bot reports with replied_at IS NULL
            for i in range(60):
                con.execute(
                    """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                       VALUES (?, ?, ?, ?, 1, '리포터', 'peer', ?)""",
                    (bot_id, human_id, f"과거 전달 완료 보고 #{i}", _iso(now - timedelta(hours=24 + i)), f"grp:hist-{i}"),
                )

            # 5 operational delays: 4 overdue tasks + 1 pending schedule with wakeup_count=3
            for i in range(4):
                con.execute(
                    """INSERT INTO tasks (title, description, status, assignees_json, created_by, priority, due_at, created_at, updated_at)
                       VALUES (?, '', 'in_progress', ?, ?, 'high', ?, ?, ?)""",
                    (f"지연 업무 #{i+1}", json.dumps([bot_id]), human_id, _iso(now - timedelta(hours=6 + i)), _iso(now - timedelta(days=2)), now_s),
                )
            con.execute(
                """INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, wakeup_count, created_at, updated_at)
                   VALUES (?, '운영', '반복 지연 일정', '점검', '', ?, 30, 'pending', 3, ?, ?)""",
                (bot_id, _iso(now - timedelta(hours=5)), _iso(now - timedelta(days=1)), now_s),
            )
            con.commit()
        finally:
            con.close()

        # Exact screenshot scenario: 0 CEO decisions, 0 respond (60 delivered=1 ignored!), 5 unblock
        st, inbox = self.broker.req("GET", "/api/inbox?limit=50")
        self.assertEqual(st, 200, inbox)
        self.assertEqual(inbox["canonical_ceo_total"], 0)
        self.assertEqual(inbox["counts"]["canonical_ceo_total"], 0)
        self.assertEqual(inbox["counts"]["decide"], 0)
        self.assertEqual(inbox["counts"]["unblock"], 5)
        self.assertEqual(inbox["counts"]["respond"], 0)
        self.assertEqual(inbox["counts"]["total_action"], 5)
        self.assertEqual(len(inbox["respond"]), 0)

        # Now seed 55 genuine unread (delivered=0) messages across 55 distinct rooms -> uncapped server total = 55!
        con = self.broker.sql()
        try:
            for i in range(55):
                con.execute(
                    """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                       VALUES (?, ?, ?, ?, 0, '리포터', 'peer', ?)""",
                    (bot_id, human_id, f"미확인 신규 문의 #{i}", _iso(now - timedelta(minutes=60 - i)), f"grp:unread-{i}"),
                )
            con.commit()
        finally:
            con.close()

        st2, inbox2 = self.broker.req("GET", "/api/inbox?limit=50")
        self.assertEqual(st2, 200, inbox2)
        self.assertEqual(inbox2["counts"]["respond"], 55, "counts.respond must report TRUE uncapped total 55, not limit=50")
        self.assertEqual(len(inbox2["respond"]), 50)
        self.assertEqual(inbox2["pagination"]["respond"], {"total": 55, "returned": 50, "has_more": True})
        self.assertEqual(inbox2["canonical_ceo_total"], 0, "Unread messages must not inflate canonical_ceo_total")

    def test_04_roomless_task_evidence_priority_no_room_creation(self) -> None:
        """Issue #550: GET /api/tasks/:id hydrates linked_schedules + message room_id + assignee statuses without creating task:* rooms."""
        now = datetime.now(timezone.utc)
        now_s = _iso(now)
        human_id = "ceo-550"
        bot_a = "bot-550"

        con = self.broker.sql()
        try:
            _seed_peer(con, human_id, "대표님", "human", "online", now_s)
            _seed_peer(con, bot_a, "알파봇", "worker", "online", now_s)
            con.execute(
                "INSERT INTO chat_rooms (id, name, members_json, created_at, updated_at) VALUES ('grp:ops-hub', '운영방', ?, ?, ?)",
                (json.dumps([human_id, bot_a]), now_s, now_s),
            )
            cur = con.execute(
                """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                   VALUES (?, ?, '최신 진행 보고: 배포 전 체크 완료', ?, 1, '알파봇', 'peer', 'grp:ops-hub')""",
                (bot_a, human_id, _iso(now - timedelta(minutes=15))),
            )
            msg_98 = int(cur.lastrowid)

            # Task #98: room_id=NULL, latest_message_id + 2 linked schedules
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, room_id, latest_message_id, created_at, updated_at)
                   VALUES (98, '룸 없는 업무 #98', '설명', 'in_progress', ?, ?, 'high', NULL, ?, ?, ?)""",
                (json.dumps([bot_a]), human_id, msg_98, _iso(now - timedelta(days=2)), now_s),
            )
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (48, ?, '운영', '1차 점검 일정 #48', '점검', '', ?, 30, 'pending', 98, ?, ?)""",
                (bot_a, _iso(now + timedelta(hours=3)), now_s, now_s),
            )
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (169, ?, '운영', '2차 점검 일정 #169', '점검', '', ?, 30, 'pending', 98, ?, ?)""",
                (bot_a, _iso(now + timedelta(hours=6)), now_s, now_s),
            )

            # Task #189: room_id=NULL, future schedule #140 in 2031 only
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, room_id, created_at, updated_at)
                   VALUES (189, '미래 일정만 있는 업무 #189', '', 'pending', ?, ?, 'normal', NULL, ?, ?)""",
                (json.dumps([bot_a]), human_id, now_s, now_s),
            )
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (140, ?, '장기', '장기 예약 #140', '추후', '', '2031-01-15T00:00:00Z', 30, 'pending', 189, ?, ?)""",
                (bot_a, now_s, now_s),
            )

            # Task #199: room_id=NULL, 0 evidence (no schedules, no messages, no updates)
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, room_id, created_at, updated_at)
                   VALUES (199, '근거 없는 업무 #199', '', 'pending', '[]', ?, 'normal', NULL, ?, ?)""",
                (human_id, now_s, now_s),
            )
            con.commit()
        finally:
            con.close()

        st98, d98 = self.broker.req("GET", "/api/tasks/98")
        self.assertEqual(st98, 200, d98)
        t98 = d98["task"]
        self.assertIsNone(t98.get("room_id"))
        self.assertEqual(t98.get("latest_message_id"), msg_98)
        self.assertEqual(t98.get("latest_message_room_id"), "grp:ops-hub")
        self.assertIn("배포 전 체크 완료", str(t98.get("latest_message_preview") or ""))
        self.assertEqual(sorted(int(s["id"]) for s in t98.get("linked_schedules", [])), [48, 169])
        self.assertTrue(any(a.get("id") == bot_a and a.get("status") == "online" for a in t98.get("assignee_statuses", [])))

        st189, d189 = self.broker.req("GET", "/api/tasks/189")
        self.assertEqual(st189, 200, d189)
        t189 = d189["task"]
        self.assertIsNone(t189.get("room_id"))
        self.assertEqual([int(s["id"]) for s in t189.get("linked_schedules", [])], [140])

        st199, d199 = self.broker.req("GET", "/api/tasks/199")
        self.assertEqual(st199, 200, d199)
        t199 = d199["task"]
        self.assertIsNone(t199.get("room_id"))
        self.assertEqual(t199.get("linked_schedules"), [])
        self.assertIsNone(t199.get("latest_message_id"))
        self.assertIsNone(t199.get("source_message_id"))

        # CRITICAL: ZERO task:* rooms force-created!
        con = self.broker.sql()
        try:
            created_task_rooms = [
                r[0]
                for r in con.execute("SELECT id FROM chat_rooms WHERE id IN ('task:98', 'task:189', 'task:199')").fetchall()
            ]
        finally:
            con.close()
        self.assertEqual(created_task_rooms, [], f"Must NEVER force-create task:* rooms, found: {created_task_rooms}")

    def test_05_real_chrome_cdp_all_5_domains_qa_matrix(self) -> None:
        """Real Headless Chrome CDP E2E covering ALL 8 issues & printing the full QA verification matrix."""
        chrome = _find_chrome()
        if not chrome:
            self.skipTest("Chrome/Chromium binary not available")

        now = datetime.now(timezone.utc)
        now_s = _iso(now)
        human_id = "ceo-cdp"
        bot_a = "bot-alpha"
        bot_b = "bot-beta"
        bot_off = "bot-muse0"

        con = self.broker.sql()
        try:
            _seed_peer(con, human_id, "대표님", "human", "online", now_s)
            _seed_peer(con, bot_a, "알파", "worker", "online", now_s)
            _seed_peer(con, bot_b, "베타", "worker", "online", now_s, backend_status="degraded", backend_error="adapter timeout")
            _seed_peer(con, bot_off, "뮤즈0", "worker", "offline", now_s)

            # 2 Orgs:
            # - org_one: 1 overdue task (#276), 0 done tasks (tests '지연 1' direct open & '완 0' disabled!)
            # - org_two: 2 overdue tasks (#183, #212), 1 done task (#265), 1 review task (#266)
            cur = con.execute(
                """INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at)
                   VALUES ('default', NULL, '유튜브팀', 'org', '채널 성장', '', ?, 'active', 7, ?, ?)""",
                (json.dumps({"lead": bot_a}), _iso(now - timedelta(days=10)), now_s),
            )
            org_one = int(cur.lastrowid)
            cur = con.execute(
                """INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at)
                   VALUES ('default', NULL, '해커톤팀', 'org', '제품 출시', '', ?, 'active', 7, ?, ?)""",
                (json.dumps({"lead": bot_b}), _iso(now - timedelta(days=10)), now_s),
            )
            org_two = int(cur.lastrowid)

            # 2 Businesses: biz_linked (with measure + 2 linked tasks) & biz_zero (0 linked tasks)
            cur = con.execute(
                """INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at)
                   VALUES ('default', NULL, '유튜브 사업', 'business', '조회수 목표', '', '{}', 'active', 7, ?, ?)""",
                (_iso(now - timedelta(days=10)), now_s),
            )
            biz_linked = int(cur.lastrowid)
            cur = con.execute(
                """INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at)
                   VALUES ('default', NULL, '신규 사업', 'business', '검증 전', '', '{}', 'active', 7, ?, ?)""",
                (_iso(now - timedelta(days=10)), now_s),
            )
            biz_zero = int(cur.lastrowid)

            con.execute(
                """INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at)
                   VALUES ('default', ?, '주간 조회수', '회', 'result', 'up', '7d', 'bot', 'api', ?, 5000, '2027-01-20', 'confirmed', 1, ?, ?)""",
                (biz_linked, bot_a, now_s, now_s),
            )

            # Explicit task IDs matching Maradot's real report (#183, #212, #265, #276) + out-of-snapshot task #901 + done #320
            def add_task(tid: int, title: str, status: str, bot: str, org_id: int | None, biz_id: int | None, *, due_h: float | None = None, done_h: float | None = None) -> None:
                con.execute(
                    """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, due_at, org_unit_id, business_unit_id, created_at, updated_at, completed_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'high', ?, ?, ?, ?, ?, ?)""",
                    (
                        tid, title, f"상세 설명 for #{tid}", status, json.dumps([bot]), human_id,
                        _iso(now + timedelta(hours=due_h)) if due_h is not None else None,
                        org_id, biz_id, _iso(now - timedelta(days=3)), now_s,
                        _iso(now - timedelta(hours=done_h)) if done_h is not None else None,
                    ),
                )

            add_task(276, "유튜브 썸네일 마감 작업", "in_progress", bot_a, org_one, biz_linked, due_h=-5)
            add_task(183, "해커톤 백엔드 점검", "in_progress", bot_b, org_two, biz_linked, due_h=-8)
            add_task(212, "해커톤 데모 리허설", "in_progress", bot_b, org_two, None, due_h=-6)
            add_task(265, "해커톤 문서 제출", "in_progress", bot_b, org_two, None, due_h=-4)
            add_task(320, "이미 완료된 업무 #320", "done", bot_a, None, None, done_h=20)
            # Out-of-snapshot old done task (#901) - we will remove it from displayed.tasks in Chrome to test /api/tasks/901 fallback!
            add_task(901, "스냅샷 외 원장 업무 #901", "in_progress", bot_a, None, None, due_h=24)

            # Item 8 (#550): Room-less tasks (#98 msg+2 schedules, #189 future schedule 2031, #199 zero evidence)
            con.execute(
                "INSERT OR IGNORE INTO chat_rooms (id, name, members_json, created_at, updated_at) VALUES ('grp:ops-550', '운영채널', ?, ?, ?)",
                (json.dumps([human_id, bot_a]), now_s, now_s),
            )
            cur_m98 = con.execute(
                """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)
                   VALUES (?, ?, '업무 #98 최신 근거 메시지', ?, 1, '알파', 'peer', 'grp:ops-550')""",
                (bot_a, human_id, _iso(now - timedelta(minutes=25))),
            )
            msg_98_cdp = int(cur_m98.lastrowid)
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, room_id, latest_message_id, created_at, updated_at)
                   VALUES (98, '룸 없는 업무 #98', '', 'in_progress', ?, ?, 'normal', NULL, ?, ?, ?)""",
                (json.dumps([bot_a]), human_id, msg_98_cdp, _iso(now - timedelta(days=1)), now_s),
            )
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (48, ?, '운영', '연결 일정 #48', '점검', '', ?, 30, 'pending', 98, ?, ?)""",
                (bot_a, _iso(now + timedelta(hours=2)), now_s, now_s),
            )
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (169, ?, '운영', '연결 일정 #169', '점검', '', ?, 30, 'pending', 98, ?, ?)""",
                (bot_a, _iso(now + timedelta(hours=5)), now_s, now_s),
            )
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, room_id, created_at, updated_at)
                   VALUES (189, '미래 일정 업무 #189', '', 'pending', ?, ?, 'normal', NULL, ?, ?)""",
                (json.dumps([bot_a]), human_id, now_s, now_s),
            )
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, created_at, updated_at)
                   VALUES (140, ?, '장기', '2031 미래 일정 #140', '장기', '', '2031-01-15T00:00:00Z', 30, 'pending', 189, ?, ?)""",
                (bot_a, now_s, now_s),
            )
            con.execute(
                """INSERT INTO tasks (id, title, description, status, assignees_json, created_by, priority, room_id, created_at, updated_at)
                   VALUES (199, '근거 없음 업무 #199', '', 'pending', '[]', ?, 'normal', NULL, ?, ?)""",
                (human_id, now_s, now_s),
            )

            # Delayed 24h schedule (#385 pending past due) + done schedule (#386)
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, wakeup_count, created_at, updated_at)
                   VALUES (385, ?, '운영', '지연된 야간 점검', '점검', '', ?, 30, 'pending', 3, ?, ?)""",
                (bot_a, _iso(now - timedelta(hours=4)), _iso(now - timedelta(hours=12)), now_s),
            )
            con.execute(
                """INSERT INTO bot_schedules (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status, wakeup_count, created_at, updated_at)
                   VALUES (386, ?, '운영', '종결된 일정 #386', '점검', '', ?, 30, 'done', 3, ?, ?)""",
                (bot_a, _iso(now - timedelta(hours=10)), _iso(now - timedelta(hours=12)), _iso(now - timedelta(hours=8))),
            )

            # Open incident (1 ops issue -> tests execKpiOpsIssues 1-item direct open!)
            con.execute(
                """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
                   VALUES ('adapter:bot-beta', '베타 어댑터 타임아웃', 'open', ?, 'system', ?)""",
                (_iso(now - timedelta(hours=2)), now_s),
            )

            # Item 4 Bot Delivery messages (all 4 reconciliation classes)
            def ins_msg(frm: str, to: str, txt: str, mins_ago: float, *, room: str, delivered: int = 0, reply_to: int | None = None) -> int:
                cur = con.execute(
                    """INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id, reply_to_id)
                       VALUES (?, ?, ?, ?, ?, ?, 'peer', ?, ?)""",
                    (frm, to, txt, _iso(now - timedelta(minutes=mins_ago)), delivered, frm, room, reply_to),
                )
                return int(cur.lastrowid)

            # 60 historical delivered=1 bot reports to human (Item 7: MUST produce 0 CEO decisions & 0 badge, NOT 55!)
            for i in range(60):
                ins_msg(bot_a, human_id, f"과거 전달 완료 리포트 #{i}", 1440 + i, room=f"grp:hist-{i}", delivered=1)

            # Bot undelivered across all 4 classes
            m_bot_act = ins_msg(human_id, bot_a, "실제 조치 필요: 업무 #276 즉시 확인", 95, room="task:276")
            m_bot_off = ins_msg(human_id, bot_off, "[보안 확인] 오프라인 뮤즈0 중요 확인", 150, room=f"direct:{bot_off}")
            m_bot_done = ins_msg(human_id, bot_a, "업무 #320 완료 안내", 1500, room="task:320")
            m_bot_sched = ins_msg("hubbot", bot_a, "⏰ [예약 일정 깨우기 · 일정 #386]", 200, room=f"direct:{bot_a}")
            con.execute(
                """INSERT INTO bot_schedule_wake_attempts (schedule_id, bot_id, room_id, message_id, woken_at)
                   VALUES (386, ?, ?, ?, ?)""",
                (bot_a, f"direct:{bot_a}", m_bot_sched, _iso(now - timedelta(minutes=200))),
            )
            m_bot_replied = ins_msg(human_id, bot_a, "답장했지만 ACK 미기록", 50, room=f"direct:{bot_a}")
            ins_msg(bot_a, human_id, "답장 완료!", 48, room=f"direct:{bot_a}", delivered=1, reply_to=m_bot_replied)

            con.commit()
        finally:
            con.close()

        # Launch real Headless Chrome CDP
        debug_port = _free_port()
        user_dir = tempfile.mkdtemp(prefix="chrome-pr542-")
        chrome_proc = subprocess.Popen(
            [
                chrome,
                f"--remote-debugging-port={debug_port}",
                f"--user-data-dir={user_dir}",
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--window-size=1440,900",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            ws_url = None
            deadline = time.time() + 15.0
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=1.0) as resp:
                        pages = json.loads(resp.read().decode("utf-8"))
                        if pages and pages[0].get("webSocketDebuggerUrl"):
                            ws_url = pages[0]["webSocketDebuggerUrl"]
                            break
                except Exception:
                    time.sleep(0.15)
            self.assertIsNotNone(ws_url, "Chrome CDP endpoint did not start")

            script = f"""
const ws = new WebSocket({json.dumps(ws_url)});
let nextId = 1;
const pending = new Map();
ws.addEventListener('message', (ev) => {{
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {{
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
    else p.resolve(msg.result);
  }}
}});
function send(method, params = {{}}) {{
  const id = nextId++;
  return new Promise((resolve, reject) => {{
    pending.set(id, {{ resolve, reject }});
    ws.send(JSON.stringify({{ id, method, params }}));
  }});
}}
ws.addEventListener('open', async () => {{
  try {{
    await send('Page.enable');
    await send('Runtime.enable');
    await send('Page.addScriptToEvaluateOnNewDocument', {{ source: "try{{localStorage.setItem('peers_bridge.lang','ko');}}catch{{}}" }});
    await send('Emulation.setDeviceMetricsOverride', {{ width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }});
    await send('Page.navigate', {{ url: {json.dumps(self.broker.base + "/dashboard")} }});
    await new Promise((r) => setTimeout(r, 1200));

    const expr = `(async () => {{
      const waitFor = async (fn, ms = 8000, label = 'cond') => {{
        const end = Date.now() + ms;
        while (Date.now() < end) {{
          try {{ if (fn()) return true; }} catch {{}}
          await new Promise(r => setTimeout(r, 60));
        }}
        throw new Error('Timed out waiting for: ' + label);
      }};
      const res = await fetch('/api/auth/session', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + {json.dumps(self.broker.hub_token)} }},
        body: '{{}}',
      }});
      if (!res.ok) throw new Error('session failed ' + res.status);
      if (typeof refresh === 'function') await refresh();
      if (typeof refreshCeoInbox === 'function') await refreshCeoInbox({{ silent: true }});
      if (typeof refreshExecutiveOverviewV4 === 'function') await refreshExecutiveOverviewV4({{ force: true }});
      await waitFor(() => window.execV4State && window.execV4State.data && !window.execV4State.data._fallback, 8000, 'exec overview loaded');
      await waitFor(() => document.getElementById('homeStripOldestWait'), 5000, 'homeStripOldestWait');

      const qaRows = [];
      const rec = (startLabel, expected, actual, actionable, restored) => {{
        qaRows.push({{ startLabel, expected, actual, actionable, restored }});
      }};

      // --- 1. Item 7 (#549): 60 historical delivered=1 reports + 5 ops delays + 0 CEO decisions -> ALL mirrored badges = 0 (NOT 55!) ---
      const inboxBadge = document.getElementById('ceoInboxBadge');
      const simplePill = document.getElementById('simplePendingPill');
      const moreDot = document.getElementById('moreToolsDot');
      const cmdItems = typeof buildCommandPaletteCatalog === 'function' ? buildCommandPaletteCatalog() : [];
      const cmdInbox = cmdItems.find(it => it && it.id === 'act:open-ceo-inbox');
      if (typeof openMobileMenu === 'function') {{
        openMobileMenu();
        await new Promise(r => setTimeout(r, 60));
      }}
      const mobInboxRow = [...document.querySelectorAll('#mobileMenuList button')].find(b => (b.textContent || '').includes('인박스') || (b.textContent || '').includes('Inbox'));
      const mobInboxMeta = mobInboxRow ? (mobInboxRow.textContent || '').trim() : '';
      if (document.getElementById('mobileMenuDialog')?.open) document.getElementById('mobileMenuDialog').close();

      rec(
        '더보기 > 인박스 배지 (#549: 55->0)',
        'canonical_ceo_total=0 (배지 숨김, 55 미표시)',
        'badgeHidden=' + Boolean(inboxBadge?.hidden) + ', pillHidden=' + Boolean(simplePill?.hidden) + ', dotHidden=' + Boolean(moreDot?.hidden) + ', cmdMeta="' + (cmdInbox?.meta || '') + '", mob="' + mobInboxMeta + '"',
        Boolean(inboxBadge?.hidden && simplePill?.hidden && !mobInboxMeta.includes('55') && !(cmdInbox?.meta)),
        '홈 유지'
      );

      // --- 2. Item 6 (#546): 0-item buttons honestly disabled (never '0 -> all') ---
      const zeroDoneBtn = document.querySelector('button[data-exec-key="org-done:{org_two}"]');
      const zeroRevBtn = document.querySelector('button[data-exec-key="org-review:{org_one}"]');
      const zeroBizStepsBtn = document.querySelector('button[data-exec-key="biz-steps:{biz_zero}"]');
      const zeroDecAllBtn = document.querySelector('#ovCardDecisions button[data-ov-key="dec-all"]');
      rec(
        '해커톤팀 완 0 / 유튜브팀 검 0 / 신규 사업 0 / 결정 0건 (#546)',
        'disabled=true & data-exec-filter=done_window (all 치환 금지)',
        'orgDoneDisabled=' + Boolean(zeroDoneBtn?.disabled) + ', filter=' + (zeroDoneBtn?.dataset?.execFilter || '') + ', orgRevDisabled=' + Boolean(zeroRevBtn?.disabled) + ', bizStepsDisabled=' + Boolean(zeroBizStepsBtn?.disabled) + ', decAllDisabled=' + Boolean(zeroDecAllBtn?.disabled),
        Boolean(zeroDoneBtn?.disabled && zeroDoneBtn?.dataset?.execFilter === 'done_window' && zeroRevBtn?.disabled && zeroBizStepsBtn?.disabled && zeroDecAllBtn?.disabled),
        '홈 유지 (무효 클릭 차단)'
      );

      // --- 3. Item 6 (#546) + Item 1 (#543): Org '지연 1' -> direct Task #276 inspector visible & Esc restores Home ---
      document.querySelector('button[data-exec-key="org-status:{org_one}"]').click();
      await waitFor(() => !document.getElementById('taskInspectorDrawer').hidden && Number(document.getElementById('taskInspectorId').value) === 276, 5000, 'org-status delayed 1 opens #276');
      const rect276 = document.getElementById('taskInspectorDrawer').getBoundingClientRect();
      const saveVisible276 = !document.getElementById('taskInspectorSaveBtn').disabled;
      document.getElementById('taskInspectorClose').click();
      await waitFor(() => document.getElementById('taskInspectorDrawer').hidden, 3000, 'close #276');
      rec(
        '유튜브팀 지연 1 (#546/#543)',
        'Task #276 상세 즉시 열림 (width>0, height>0)',
        'Task #276 (' + Math.round(rect276.width) + 'x' + Math.round(rect276.height) + ')',
        Boolean(rect276.width > 0 && rect276.height > 0 && saveVisible276),
        '닫기 -> 경영 홈 복귀'
      );

      // --- 3b. Item 6 (#546): Org '진행 N=3' (해커톤팀) -> org_detail in_progress filter applied & task list focused + Back ---
      document.querySelector('button[data-exec-key="org-inprog:{org_two}"]').click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && document.querySelector('#execDetailSpace [data-exec-tasks-scope="org"]')?.dataset.execTasksLoaded === 'true', 5000, 'org_two in_progress N=3 loaded');
      const orgTwoIds = [...document.querySelectorAll('#execDetailSpace tr[data-exec-task-id]')].map(r => Number(r.dataset.execTaskId)).sort((a,b) => a-b);
      const orgTwoTasksFocused = !!document.querySelector('#execDetailSpace [data-exec-section="tasks"].is-focused');
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from org_two inprog');
      rec(
        '해커톤팀 진행 3 (#546: N>1)',
        'in_progress 필터 [#183,#212,#265] + 업무 목록 포커스',
        'rows=' + JSON.stringify(orgTwoIds) + ', tasksFocused=' + orgTwoTasksFocused,
        JSON.stringify(orgTwoIds) === '[183,212,265]' && orgTwoTasksFocused,
        '← 경영 홈 복귀'
      );

      // --- 3c. Item 6 (#546): Org '막힘 1' (해커톤팀 degraded bot-beta) -> direct queues filtered to bot-beta + Back ---
      document.querySelector('button[data-exec-key="org-status:{org_two}"]').click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && window.execDetailState?.routeType === 'queues' && window.execDrawersState?.bot?.botId === 'bot-beta', 5000, 'org_two blocked 1 opens bot-beta');
      const blockedBotParam = window.execDrawersState?.bot?.botId || '';
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from org_two blocked');
      rec(
        '해커톤팀 막힘 1 (#546)',
        'bot-beta 전달 큐 직행 필터',
        'routeType=queues, botId=' + blockedBotParam,
        blockedBotParam === 'bot-beta',
        '← 경영 홈 복귀'
      );

      // --- 4. Item 1 (#543): Executive Home Overdue (4건) -> click #183, #212, #265, #276 in-snapshot -> visible inspector + close restores overdue drilldown! ---
      document.querySelector('button[data-exec-key="v4c-donut:overdue"]').click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && document.querySelector('#execDetailSpace [data-exec-tasks-scope="kpi_tasks"]')?.dataset.execTasksLoaded === 'true', 5000, 'overdue drilldown loaded');
      const overdueRowIds = [...document.querySelectorAll('#execDetailSpace tr[data-exec-task-id]')].map(r => Number(r.dataset.execTaskId)).sort((a,b) => a-b);
      const checkedOverdue = [];
      for (const tid of [183, 212, 265, 276]) {{
        const btn = document.querySelector('#execDetailSpace tr[data-exec-task-id="' + tid + '"] button');
        btn.click();
        await waitFor(() => !document.getElementById('taskInspectorDrawer').hidden && Number(document.getElementById('taskInspectorId').value) === tid, 4000, 'open task ' + tid);
        const r = document.getElementById('taskInspectorDrawer').getBoundingClientRect();
        checkedOverdue.push({{ tid, w: Math.round(r.width), h: Math.round(r.height) }});
        document.getElementById('taskInspectorClose').click();
        await waitFor(() => document.getElementById('taskInspectorDrawer').hidden, 3000, 'close task ' + tid);
      }}
      const drilldownStillOverdue = !document.getElementById('execDetailSpace').hidden && window.execDrawersState.drilldown.taskFilter === 'overdue';
      rec(
        '기한 초과 4건 -> #183/#212/#265/#276 업무 상세 (#543)',
        '4개 모두 visible(w>0,h>0) & 닫기 시 overdue 드릴다운 복원',
        'rows=' + JSON.stringify(overdueRowIds) + ', opened=' + checkedOverdue.map(x => '#' + x.tid + '(' + x.w + 'x' + x.h + ')').join(','),
        checkedOverdue.length === 4 && checkedOverdue.every(x => x.w > 0 && x.h > 0),
        drilldownStillOverdue ? 'overdue 드릴다운 유지' : '복원 실패'
      );

      // --- 5. Item 1 (#543): Out-of-snapshot cache-miss /api/tasks/901 fallback + nonexistent #999999 explicit error ---
      if (window.displayed && Array.isArray(window.displayed.tasks)) {{
        window.displayed.tasks = window.displayed.tasks.filter(x => Number(x.id) !== 901);
      }}
      await window.execOpenTaskSafe(901, null);
      await waitFor(() => !document.getElementById('taskInspectorDrawer').hidden && Number(document.getElementById('taskInspectorId').value) === 901, 5000, 'out-of-snapshot #901 fetched');
      const rect901 = document.getElementById('taskInspectorDrawer').getBoundingClientRect();
      const title901 = document.getElementById('taskInspectorTitle').value;
      document.getElementById('taskInspectorClose').click();
      await waitFor(() => document.getElementById('taskInspectorDrawer').hidden, 3000, 'close #901');
      await window.execOpenTaskSafe(999999, null);
      await waitFor(() => !document.getElementById('toastNotice').hidden && (document.getElementById('toastNotice').textContent || '').includes('999999'), 4000, '404 toast for #999999');
      const errToast999 = document.getElementById('toastNotice').textContent.trim();
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from overdue');
      rec(
        '캐시 미스 #901 / 없는 #999999 (#543)',
        '#901 /api/tasks/901 조회 열림 + #999999 명시적 오류 토스트',
        '#901="' + title901 + '"(' + Math.round(rect901.width) + 'x' + Math.round(rect901.height) + '), #999999="' + errToast999 + '"',
        Boolean(rect901.width > 0 && title901.includes('901') && errToast999.includes('999999')),
        '닫기 + ← 경영 홈 복귀'
      );

      // --- 6. Item 6 (#546): Business bullet, Business steps N=2, Ops 24h delayed 1, Ops issue 1 ---
      document.querySelector('button[data-exec-key="biz-result:{biz_linked}"]').click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-exec-section="measures"].is-focused'), 4000, 'biz-result measures');
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from biz');
      rec('유튜브 사업 실적 (#546)', 'measures 섹션 포커스', 'business_detail?section=measures', true, '← 경영 홈 복귀');

      document.querySelector('button[data-exec-key="biz-steps:{biz_linked}"]').click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && document.querySelector('#execDetailSpace [data-exec-tasks-scope="business"]')?.dataset.execTasksLoaded === 'true', 5000, 'biz-steps N=2 loaded');
      const bizStepIds = [...document.querySelectorAll('#execDetailSpace tr[data-exec-task-id]')].map(r => Number(r.dataset.execTaskId)).sort((a,b) => a-b);
      const bizTasksFocused = !!document.querySelector('#execDetailSpace [data-exec-section="steps"].is-focused');
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from biz steps');
      rec(
        '유튜브 사업 진행 업무 2 (#546: N>1)',
        '연결 업무 [#183,#276] + steps 섹션 포커스',
        'rows=' + JSON.stringify(bizStepIds) + ', stepsFocused=' + bizTasksFocused,
        JSON.stringify(bizStepIds) === '[183,276]' && bizTasksFocused,
        '← 경영 홈 복귀'
      );

      document.querySelector('button[data-exec-key="execOpsDelayed24h"]').click();
      await waitFor(() => (!document.getElementById('scheduleInspectorDrawer')?.hidden) || (!document.getElementById('execDetailSpace').hidden && (document.getElementById('execDetailSpace').textContent || '').includes('지연된 야간 점검')), 5000, 'ops delayed 24h #385');
      const openedSchedDrawer = !document.getElementById('scheduleInspectorDrawer')?.hidden;
      const schedTitleText = document.getElementById('schedInspTitle')?.textContent?.trim() || '';
      const hasSched385 = openedSchedDrawer
        ? schedTitleText.includes('지연된 야간 점검')
        : (document.getElementById('execDetailSpace').textContent || '').includes('지연된 야간 점검');
      if (openedSchedDrawer) {{
        document.getElementById('schedInspCloseBtn')?.click();
        document.getElementById('homeViewOverviewBtn')?.click();
        await waitFor(() => document.getElementById('scheduleInspectorDrawer').hidden && !document.body.classList.contains('schedule-mode'), 4000, 'back from schedule drawer (hidden=' + document.getElementById('scheduleInspectorDrawer')?.hidden + ', schedMode=' + document.body.classList.contains('schedule-mode') + ')');
      }} else {{
        document.getElementById('execDetailBackBtn').click();
        await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from ops delayed 24h');
      }}
      rec('24h 지연 일정 1 (#546)', '지연 일정 #385 직행 표시', (openedSchedDrawer ? 'scheduleInspector="' + schedTitleText + '"' : 'ops_failures=#385') + ', ok=' + hasSched385, hasSched385, '← 경영 홈 복귀');

      document.querySelector('button[data-exec-key="execKpiOpsIssues"]').click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && window.execDecisionState?.selectedId === 'incident:adapter:bot-beta', 5000, 'ops issue 1 direct');
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from ops issue');
      rec('운영 이슈 1 (#546)', 'incident:adapter:bot-beta 상세 직행', 'selectedId=incident:adapter:bot-beta', true, '← 경영 홈 복귀');

      // --- 7. Item 4 (#544): Honest Bot Delivery Queue 4-class breakdown & 1:1 ID parity in Chrome (both ops card & home strip pill) ---
      const botPillCount = document.getElementById('homeStripBotStuck')?.dataset?.botActionableCount || '';
      const opsBotAct = document.getElementById('execOpsBotDelivery')?.dataset?.botActionableCount || '';
      document.getElementById('homeStripBotStuck').click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && document.querySelectorAll('#execDetailSpace tr[data-exec-bot-msg-id]').length === 1, 5000, 'homeStripBotStuck opens actionable 1 row');
      const stripActIds = [...document.querySelectorAll('#execDetailSpace tr[data-exec-bot-msg-id]')].map(r => Number(r.dataset.execBotMsgId));
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from homeStripBotStuck');
      rec(
        '홈 스트립 봇 조치 대기 1 (#544)',
        'actionable_pending #{m_bot_act} 직행',
        'stripActIds=' + JSON.stringify(stripActIds),
        stripActIds.length === 1 && stripActIds[0] === {m_bot_act},
        '← 경영 홈 복귀'
      );
      document.getElementById('execOpsBotDelivery').click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && document.querySelectorAll('#execDetailSpace tr[data-exec-bot-msg-id]').length === 1, 5000, 'actionable_pending 1 row');
      const actDomIds = [...document.querySelectorAll('#execDetailSpace tr[data-exec-bot-msg-id]')].map(r => Number(r.dataset.execBotMsgId));
      // Switch to each of the other 3 classes + all
      document.querySelector('#execDetailSpace button[data-bot-class="offline_waiting"]').click();
      await waitFor(() => document.querySelectorAll('#execDetailSpace tr[data-exec-bot-msg-id]').length === 1 && Number(document.querySelector('#execDetailSpace tr[data-exec-bot-msg-id]').dataset.execBotMsgId) === {m_bot_off}, 5000, 'offline_waiting 1 row');
      document.querySelector('#execDetailSpace button[data-bot-class="delivery_ack_unknown"]').click();
      await waitFor(() => document.querySelectorAll('#execDetailSpace tr[data-exec-bot-msg-id]').length === 1 && Number(document.querySelector('#execDetailSpace tr[data-exec-bot-msg-id]').dataset.execBotMsgId) === {m_bot_replied}, 5000, 'delivery_ack_unknown 1 row');
      const unkRowText = document.querySelector('#execDetailSpace tr[data-exec-bot-msg-id="{m_bot_replied}"]').textContent || '';
      document.querySelector('#execDetailSpace button[data-bot-class="resolved_or_informational"]').click();
      await waitFor(() => document.querySelectorAll('#execDetailSpace tr[data-exec-bot-msg-id]').length === 2, 5000, 'resolved_or_informational 2 rows');
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from bot queue');
      rec(
        '봇 조치/큐 1/5 (#544)',
        '조치1(#{m_bot_act})/오프1(#{m_bot_off})/불명1(#{m_bot_replied})/종결2 분리',
        'strip=' + botPillCount + ', ops=' + opsBotAct + ', actDom=' + JSON.stringify(actDomIds) + ', unkHasGuard=' + unkRowText.includes('작업 완료 미확인'),
        Boolean(botPillCount === '1' && opsBotAct === '1' && actDomIds.length === 1 && actDomIds[0] === {m_bot_act} && unkRowText.includes('작업 완료 미확인')),
        '← 경영 홈 복귀'
      );

      // --- 8. Item 5 (#545): '최장 대기' exact target click -> highlighted & scrolled exact message_id ---
      const owBtn = document.getElementById('homeStripOldestWait');
      const owMsgAttr = owBtn?.getAttribute('data-oldest-wait-msg-id') || '';
      owBtn.click();
      await waitFor(() => !document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace tr[data-exec-bot-msg-id="{m_bot_act}"][data-exec-focused-target="1"]'), 5000, 'oldest wait exact bot row focused');
      const focusedRowCls = document.querySelector('#execDetailSpace tr[data-exec-bot-msg-id="{m_bot_act}"]').classList.contains('is-focused-target');
      document.getElementById('execDetailBackBtn').click();
      await waitFor(() => document.getElementById('execDetailSpace').hidden, 4000, 'back from oldest wait');
      rec(
        '최장 대기 (#545: 정확 타깃)',
        'bot_delivery #{m_bot_act} 행 포커스+하이라이트',
        'attrMsgId=' + owMsgAttr + ', highlighted=' + focusedRowCls,
        Boolean(owMsgAttr === '{m_bot_act}' && focusedRowCls),
        '← 경영 홈 복귀'
      );

      // --- 8b. Item 8 (#550): Room-less task evidence priority (#98 msg+2 schedules, #189 future schedule, #199 0 evidence) ---
      await window.execOpenTaskSafe(98, null);
      await waitFor(() => !document.getElementById('taskInspectorDrawer').hidden && Number(document.getElementById('taskInspectorId').value) === 98 && !!document.querySelector('[data-ti-jump-msg-id="{msg_98_cdp}"]'), 5000, 'room-less #98 evidence');
      const sched98Count = document.querySelectorAll('#taskInspectorSchedulesList .ti-sched-row').length;
      const hasJump98 = !!document.querySelector('[data-ti-jump-msg-id="{msg_98_cdp}"]');
      document.getElementById('taskInspectorClose').click();
      await waitFor(() => document.getElementById('taskInspectorDrawer').hidden, 3000, 'close #98');
      rec(
        '룸 없는 업무 #98 (#550: 일정+메시지)',
        '연결 일정 2건 + 최신 메시지 바로가기 (방 강제생성 없음)',
        'schedules=' + sched98Count + ', jumpMsg=' + hasJump98,
        Boolean(sched98Count === 2 && hasJump98),
        '닫기 -> 경영 홈 복귀'
      );

      await window.execOpenTaskSafe(189, null);
      await waitFor(() => !document.getElementById('taskInspectorDrawer').hidden && Number(document.getElementById('taskInspectorId').value) === 189 && document.querySelectorAll('#taskInspectorSchedulesList .ti-sched-row').length === 1, 5000, 'room-less #189 future schedule');
      const sched189Text = document.getElementById('taskInspectorSchedulesList')?.textContent || '';
      document.getElementById('taskInspectorClose').click();
      await waitFor(() => document.getElementById('taskInspectorDrawer').hidden, 3000, 'close #189');
      rec(
        '룸 없는 업무 #189 (#550: 2031 일정)',
        '미래 일정 #140 직접 표시',
        'hasFuture2031=' + sched189Text.includes('2031'),
        sched189Text.includes('2031'),
        '닫기 -> 경영 홈 복귀'
      );

      await window.execOpenTaskSafe(199, null);
      await waitFor(() => !document.getElementById('taskInspectorDrawer').hidden && Number(document.getElementById('taskInspectorId').value) === 199 && !!document.querySelector('[data-ti-empty-evidence="1"]'), 5000, 'room-less #199 empty evidence ko');
      const empty199TextKo = (document.querySelector('[data-ti-empty-evidence="1"]')?.textContent || '').trim();
      document.getElementById('taskInspectorClose').click();
      await waitFor(() => document.getElementById('taskInspectorDrawer').hidden, 3000, 'close #199 ko');

      // Bilingual locale verification (ko -> en -> ko) via real #langToggle on room-less #199
      document.getElementById('langToggle')?.click();
      await waitFor(() => localStorage.getItem('peers_bridge.lang') === 'en', 3000, 'switch lang en');
      await window.execOpenTaskSafe(199, null);
      await waitFor(() => !document.getElementById('taskInspectorDrawer').hidden && Number(document.getElementById('taskInspectorId').value) === 199 && !!document.querySelector('[data-ti-empty-evidence="1"]'), 5000, 'room-less #199 empty evidence en');
      const empty199TextEn = (document.querySelector('[data-ti-empty-evidence="1"]')?.textContent || '').trim();
      document.getElementById('taskInspectorClose').click();
      await waitFor(() => document.getElementById('taskInspectorDrawer').hidden, 3000, 'close #199 en');
      document.getElementById('langToggle')?.click();
      await waitFor(() => localStorage.getItem('peers_bridge.lang') === 'ko', 3000, 'restore lang ko');

      rec(
        '룸 없는 업무 #199 (#550: 근거 없음)',
        '명시적 근거 없음 안내 표시 (ko/en 양 언어)',
        'ko="' + empty199TextKo + '", en="' + empty199TextEn + '"',
        empty199TextKo.includes('근거 없음') && empty199TextEn.includes('no evidence'),
        '닫기 -> 경영 홈 복귀'
      );

      return {{ qaRows }};
    }})()`;
    const evRes = await send('Runtime.evaluate', {{ expression: expr, awaitPromise: true, returnByValue: true }});
    if (evRes.exceptionDetails) {{
      console.error('EVAL_ERR', JSON.stringify(evRes.exceptionDetails));
      process.exit(1);
    }}

    // --- 9. Item 5 (#545): Already-resolved race test! Resolve m_bot_act in DB before clicking stale #homeStripOldestWait ---
    // Done via second eval after Python marks m_bot_act delivered=1 in SQLite? Actually we can trigger race via fetch or inline API?
    // No! Let's return here, mutate synthetic test DB in Python, and run a second short eval on the SAME open page!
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
                proc = subprocess.run(["bun", fh.name], capture_output=True, text=True, timeout=45, check=False)
            self.assertEqual(proc.returncode, 0, f"Chrome CDP QA failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            data = json.loads(proc.stdout)
            qa_rows = data["qaRows"]
            for row in qa_rows:
                self.assertTrue(row["actionable"], f"QA row failed: {row}")

            # --- 9. Item 5 (#545) Already-resolved race in Real Chrome ---
            # Simulate item resolved in DB between render and click on #homeStripOldestWait!
            race_script = f"""
const ws = new WebSocket({json.dumps(ws_url)});
let nextId = 1;
const pending = new Map();
ws.addEventListener('message', (ev) => {{
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {{
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
    else p.resolve(msg.result);
  }}
}});
function send(method, params = {{}}) {{
  const id = nextId++;
  return new Promise((resolve, reject) => {{
    pending.set(id, {{ resolve, reject }});
    ws.send(JSON.stringify({{ id, method, params }}));
  }});
}}
ws.addEventListener('open', async () => {{
  try {{
    await send('Runtime.enable');
    const expr = `(async () => {{
      const waitFor = async (fn, ms = 6000, label = 'cond') => {{
        const end = Date.now() + ms;
        while (Date.now() < end) {{
          try {{ if (fn()) return true; }} catch {{}}
          await new Promise(r => setTimeout(r, 60));
        }}
        throw new Error('Timed out waiting for: ' + label);
      }};
      // Keep stale oldest_wait in DOM (rendered BEFORE DB resolution), then click!
      const btn = document.getElementById('homeStripOldestWait');
      const beforeMsgId = btn.getAttribute('data-oldest-wait-msg-id');
      btn.click();
      await waitFor(() => !document.getElementById('toastNotice').hidden && (document.getElementById('toastNotice').textContent || '').includes('이미 해소된 항목입니다'), 5000, 'already-resolved toast');
      const toastText = document.getElementById('toastNotice').textContent.trim();
      await waitFor(() => document.getElementById('homeStripOldestWait')?.disabled === true, 5000, 'strip refreshed to disabled/empty');
      return {{ beforeMsgId, toastText, afterDisabled: Boolean(document.getElementById('homeStripOldestWait')?.disabled) }};
    }})()`;
    const evRes = await send('Runtime.evaluate', {{ expression: expr, awaitPromise: true, returnByValue: true }});
    if (evRes.exceptionDetails) {{
      console.error('RACE_EVAL_ERR', JSON.stringify(evRes.exceptionDetails));
      process.exit(1);
    }}
    console.log(JSON.stringify(evRes.result.value));
    process.exit(0);
  }} catch (e) {{
    console.error('RACE_CDP_ERR', e);
    process.exit(1);
  }}
}});
"""
            # Resolve m_bot_act in our synthetic SQLite DB BEFORE clicking the stale rendered button
            con = self.broker.sql()
            try:
                con.execute("UPDATE messages SET delivered = 1 WHERE id = ?", (m_bot_act,))
                con.commit()
            finally:
                con.close()

            with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
                fh.write(race_script)
                fh.flush()
                proc_race = subprocess.run(["bun", fh.name], capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(proc_race.returncode, 0, f"Chrome race test failed:\nSTDOUT:\n{proc_race.stdout}\nSTDERR:\n{proc_race.stderr}")
            race_out = json.loads(proc_race.stdout)
            self.assertEqual(race_out["beforeMsgId"], str(m_bot_act))
            self.assertIn("이미 해소된 항목입니다", race_out["toastText"])
            self.assertTrue(race_out["afterDisabled"])
            qa_rows.append(
                {
                    "startLabel": "최장 대기 (#545: 해소 경합)",
                    "expected": "이미 해소 안내 + 재집계 후 비활성",
                    "actual": f"toast='{race_out['toastText']}', disabled={race_out['afterDisabled']}",
                    "actionable": True,
                    "restored": "경영 홈 스트립 자동 갱신",
                }
            )

            # Verify ZERO task:* rooms were force-created during Chrome inspection (#550)
            con = self.broker.sql()
            try:
                forced_rooms = [
                    r[0]
                    for r in con.execute("SELECT id FROM chat_rooms WHERE id IN ('task:98', 'task:189', 'task:199')").fetchall()
                ]
            finally:
                con.close()
            self.assertEqual(forced_rooms, [], f"Chrome UI must NEVER force-create task:* rooms: {forced_rooms}")

            # Print full Real-Browser QA Verification Table
            print("\n| 출발 라벨 | expected ID·조건 | 결과 ID·행 | 실제 조치 가능 | 복귀 |")
            print("| --- | --- | --- | --- | --- |")
            for row in qa_rows:
                print(
                    f"| {row['startLabel']} | {row['expected']} | {row['actual']} | "
                    f"{'PASS' if row['actionable'] else 'FAIL'} | {row['restored']} |"
                )
        finally:
            if chrome_proc.poll() is None:
                chrome_proc.terminate()
                try:
                    chrome_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    chrome_proc.kill()
            shutil.rmtree(user_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
