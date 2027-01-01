"""Regression & Live Chrome E2E tests for GitHub Issue #494.

Covers all 4+1 requirements from CEO live review & Maradot audit:
1. Cell-level clickable & keyboard-accessible drilldowns in 01 조직 & 02 사업
   with exact server SSOT task_ids parity.
2. Topology-only `.switches` hidden on Home (and non-Topology views) and visible
   only on Topology view.
3. Dense, non-duplicative Home top strip (`#homeLiveOpsStrip` inside `#instrumentsBar`)
   with real server-measured operational signals (actionable/stuck/silent/orphan pills,
   oldest pending wait age, KST sync time + SSE).
4. Separated SSOT queue popover (`#queueLight`) + full server pagination & original
   `room_id` preservation across Human Unread (55 rows), Bot Delivery (55 rows for
   one bot across direct/grp/peer/task rooms, `'상세'` opens message drawer NEVER
   just bot inspector), and Legacy Orphans (20 rows paginating past 15), plus
   root-cause fixes for:
   (a) Virtual target ack (`dashboard` approval relays on decide/cancel, `hubbot` receipts)
   (b) Read-only history vs explicit receipt contract (`GET /api/messages` and default
       `POST /list-room-messages` stay strictly read-only; explicit `POST /list-room-messages`
       with `mark_delivered: true` and `POST /poll-messages` ack bot receipts without mutating
       admin/human callers)
   (c) Fail-closed silent routine classification & suppression (no false positives on
       `notify_mode='off'` senders, mixed failure/incident prose, or bare `silent: true`).
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from tests import test_board_topic_colors as live
from tests.test_hubbot_job_cards_ui import CONTRAST_JS
from tests.test_issue_478_exec_dashboard_v4_backend import BrokerHarness

SHOT_DIR = Path(os.environ.get("ISSUE_494_SHOTS_DIR") or "/tmp/issue-494-screenshots")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Issue494BackendQueueAndRootCauseTests(unittest.TestCase):
    """Backend synthetic DB tests for (4a)/(4b)/(4c) and full server pagination."""

    def setUp(self) -> None:
        self.h = BrokerHarness()
        self.h.start()
        self.addCleanup(self.h.close)

    def test_4a_virtual_target_approval_relay_and_hubbot_ack(self) -> None:
        # Register a requester bot BEFORE any human peer exists -> approval relay targets 'dashboard'
        st, bot = self.h.req("POST", "/register", {
            "pid": 61001, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Approval Bot", "logical_name": "ApprBot",
        })
        self.assertEqual(st, 200, bot)
        bot_id = str(bot["id"])

        # 1) Create approval #1 -> relay_message_id has to_id='dashboard', delivered=0
        st, ap1 = self.h.req("POST", "/api/approvals", {
            "requester_id": bot_id,
            "title": "가상 대상 승인 테스트 1",
            "summary": "결정 시 dashboard relay가 delivered=1 되어야 함",
        })
        self.assertEqual(st, 201, ap1)
        ap1_id = int(ap1["approval"]["id"])
        relay1_id = int(ap1["approval"]["relay_message_id"])
        row1 = self.h.sql_all("SELECT to_id, delivered FROM messages WHERE id = ?", (relay1_id,))[0]
        self.assertEqual(row1[0], "dashboard")
        self.assertEqual(row1[1], 0)

        # Decide approval #1 -> dashboard relay MUST transition to delivered=1
        st, dec1 = self.h.req_as_person("POST", f"/api/approvals/{ap1_id}/decide", {"decision": "approved", "decided_by": "dashboard", "note": "확인"})
        self.assertEqual(st, 200, dec1)
        after1 = self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (relay1_id,))[0][0]
        self.assertEqual(after1, 1, "deciding approval must mark virtual 'dashboard' relay delivered=1")

        # 2) Create approval #2 -> cancel -> dashboard relay MUST transition to delivered=1
        st, ap2 = self.h.req("POST", "/api/approvals", {
            "requester_id": bot_id,
            "title": "가상 대상 승인 테스트 2",
            "summary": "취소 시 dashboard relay가 delivered=1 되어야 함",
        })
        self.assertEqual(st, 201, ap2)
        ap2_id = int(ap2["approval"]["id"])
        relay2_id = int(ap2["approval"]["relay_message_id"])
        st, can2 = self.h.req_as_person("POST", f"/api/approvals/{ap2_id}/cancel", {"reason": "불필요", "decided_by": "dashboard"})
        self.assertEqual(st, 200, can2)
        after2 = self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (relay2_id,))[0][0]
        self.assertEqual(after2, 1, "cancelling approval must mark virtual 'dashboard' relay delivered=1")

        # 3) HubBot-requested approval decided -> relay starts at delivered=0, transitions to 1,
        #    receipt to 'hubbot' and async processHubBotTurn offline fallback to 'dashboard' are
        #    both born atomically with delivered=1 (never transiently observed as delivered=0!).
        st, ap3 = self.h.req("POST", "/api/approvals", {
            "requester_id": "hubbot",
            "title": "허브봇 자체 승인 테스트",
            "summary": "허브봇 영수증이 delivered=0으로 남지 않아야 함",
        })
        self.assertEqual(st, 201, ap3)
        ap3_id = int(ap3["approval"]["id"])
        relay3_id = int(ap3["approval"]["relay_message_id"])
        row3 = self.h.sql_all("SELECT to_id, delivered FROM messages WHERE id = ?", (relay3_id,))[0]
        self.assertEqual(row3[0], "dashboard")
        self.assertEqual(row3[1], 0, "pending approval relay must start delivered=0 before decision")

        st, dec3 = self.h.req_as_person("POST", f"/api/approvals/{ap3_id}/decide", {"decision": "approved", "decided_by": "dashboard"})
        self.assertEqual(st, 200, dec3)
        self.assertEqual(
            self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (relay3_id,))[0][0],
            1,
            "deciding ap3 must mark its dashboard relay delivered=1",
        )

        # Actively read SQLite WAL while async processHubBotTurn writes the hubbot -> dashboard
        # offline fallback reply: assert ZERO transient delivered=0 rows on every read snapshot,
        # and verify the fallback row actually lands born-settled with delivered=1.
        deadline = time.monotonic() + 5.0
        fallback_rows: list[tuple[Any, ...]] = []
        while time.monotonic() < deadline:
            undelivered_virtual = self.h.sql_all(
                "SELECT id, to_id FROM messages WHERE delivered = 0 AND to_id IN ('dashboard', 'hubbot')",
            )
            self.assertEqual(
                undelivered_virtual,
                [],
                f"virtual targets leaked transient/persisted undelivered rows: {undelivered_virtual}",
            )
            fallback_rows = self.h.sql_all(
                "SELECT id, delivered FROM messages WHERE from_id = 'hubbot' AND to_id = 'dashboard' AND id > ?",
                (relay3_id,),
            )
            if fallback_rows:
                break
        self.assertTrue(
            fallback_rows,
            "expected async processHubBotTurn offline fallback row (hubbot -> dashboard) to be written",
        )
        self.assertTrue(
            all(int(r[1]) == 1 for r in fallback_rows),
            f"hubbot -> dashboard fallback row must be born atomically with delivered=1: {fallback_rows}",
        )

    def test_4b_readonly_history_vs_explicit_bot_receipt_contract(self) -> None:
        st, human = self.h.req("POST", "/api/peers", {"alias": "대표", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        human_id = str(human["id"])

        st, mcp_bot = self.h.req("POST", "/register", {
            "pid": 61002, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "MCP Duet Bot", "logical_name": "DuetMCP",
        })
        self.assertEqual(st, 200, mcp_bot)
        bot_id = str(mcp_bot["id"])
        self.h.sql_exec("UPDATE peers SET role = 'mcp' WHERE id = ?", (bot_id,))

        st, other_bot = self.h.req("POST", "/register", {
            "pid": 61003, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Other Bot", "logical_name": "OtherBot",
        })
        self.assertEqual(st, 200, other_bot)
        other_id = str(other_bot["id"])

        st, tok = self.h.req("POST", f"/api/peers/{bot_id}/tokens", {"label": "duet-tok"})
        self.assertEqual(st, 201, tok)
        bot_token = str(tok["token"])

        # Send 2 messages to DuetMCP (direct + group) + 1 to OtherBot (group) + 1 extra direct for /poll-messages
        room_grp = "grp:duet-room"
        self.h.sql_exec(
            "INSERT INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at) VALUES (?, 'Duet Room', ?, 0, 0, ?, ?)",
            (room_grp, json.dumps([human_id, bot_id, other_id]), _iso(datetime.now(timezone.utc)), _iso(datetime.now(timezone.utc))),
        )
        st, m1 = self.h.req("POST", "/api/messages", {"from_id": human_id, "to_id": bot_id, "text": "duet direct 1", "room_id": f"direct:{bot_id}"})
        self.assertEqual(st, 201, m1)
        st, m2 = self.h.req("POST", "/api/messages", {"from_id": human_id, "to_id": bot_id, "text": "duet grp 1", "room_id": room_grp})
        self.assertEqual(st, 201, m2)
        st, m3 = self.h.req("POST", "/api/messages", {"from_id": human_id, "to_id": other_id, "text": "other grp 1", "room_id": room_grp})
        self.assertEqual(st, 201, m3)

        # 1) Admin (hub token), person cookie, AND authenticated bot GET /api/messages MUST ALL stay 100% read-only!
        for url_path, kw in (
            (f"/api/messages?room_id=direct:{bot_id}", {}),
            (f"/api/messages?room_id=direct:{bot_id}", {"token": bot_token}),
            (f"/api/messages?room_id=direct:{bot_id}&mark_delivered=1", {"token": bot_token}),
            (f"/api/messages?room_id={room_grp}&since_id=0&mark_delivered=true", {"token": bot_token}),
            (f"/api/rooms/{room_grp}/messages", {"token": bot_token}),
        ):
            st, _ = self.h.req("GET", url_path, **kw)
            self.assertEqual(st, 200, url_path)
        st, _ = self.h.req_as_person("GET", f"/api/messages?room_id={room_grp}")
        self.assertEqual(st, 200)
        self.assertEqual(
            self.h.sql_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (bot_id,))[0][0],
            2,
            "HTTP GET /api/messages and /api/rooms/:id/messages must NEVER mutate delivered",
        )

        # 2) Default POST /list-room-messages (without mark_delivered: true) MUST remain strictly read-only for bots too!
        st, _ = self.h.req("POST", "/list-room-messages", {"room_id": room_grp}, token=bot_token)
        self.assertEqual(st, 200)
        st, _ = self.h.req("POST", "/list-room-messages", {"room_id": f"direct:{bot_id}"}, token=bot_token)
        self.assertEqual(st, 200)
        self.assertEqual(
            self.h.sql_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (bot_id,))[0][0],
            2,
            "Default POST /list-room-messages must NEVER auto-ack without explicit mark_delivered: true",
        )

        # 3) Hub-token and human peer-token callers stay strictly read-only EVEN IF mark_delivered: true is passed!
        st, htok = self.h.req("POST", f"/api/peers/{human_id}/tokens", {"label": "human-tok"})
        self.assertEqual(st, 201, htok)
        human_token = str(htok["token"])
        st, _ = self.h.req("POST", "/list-room-messages", {"room_id": room_grp, "mark_delivered": True})
        self.assertEqual(st, 200)
        st, _ = self.h.req("POST", "/list-room-messages", {"room_id": room_grp, "mark_delivered": True}, token=human_token)
        self.assertEqual(st, 200)
        self.assertEqual(
            self.h.sql_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (bot_id,))[0][0],
            2,
            "Hub-token and human callers must remain read-only even with mark_delivered: true",
        )

        # 4) Bot calling POST /list-room-messages with explicit mark_delivered: true (and peek != true)
        #    marks ONLY its own returned messages delivered=1, leaving direct m1 and OtherBot m3 untouched!
        st, _ = self.h.req("POST", "/list-room-messages", {"room_id": room_grp, "mark_delivered": True, "peek": True}, token=bot_token)
        self.assertEqual(st, 200)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m2["id"],))[0][0], 0)

        st, res_grp = self.h.req("POST", "/list-room-messages", {"room_id": room_grp, "mark_delivered": True}, token=bot_token)
        self.assertEqual(st, 200, res_grp)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m2["id"],))[0][0], 1)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m1["id"],))[0][0], 0)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m3["id"],))[0][0], 0)

        # 5) Official POST /poll-messages boundary continues to mark delivered=1 (while mark_delivered: false peeks)
        st, poll_peek = self.h.req("POST", "/poll-messages", {"id": bot_id, "mark_delivered": False}, token=bot_token)
        self.assertEqual(st, 200, poll_peek)
        self.assertEqual([m["id"] for m in poll_peek["messages"]], [m1["id"]])
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m1["id"],))[0][0], 0)

        st, poll_ack = self.h.req("POST", "/poll-messages", {"id": bot_id}, token=bot_token)
        self.assertEqual(st, 200, poll_ack)
        self.assertEqual([m["id"] for m in poll_ack["messages"]], [m1["id"]])
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m1["id"],))[0][0], 1)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m3["id"],))[0][0], 0)

    def test_4c_silent_routine_counterexamples_and_strict_gates(self) -> None:
        """Fail-closed regression tests for Maradot's exact Counterexamples A & B + outbound payload gates."""
        now = datetime.now(timezone.utc)
        st, human = self.h.req("POST", "/api/peers", {"alias": "대표", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        human_id = str(human["id"])

        st, bot_normal = self.h.req("POST", "/register", {
            "pid": 61010, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Ordinary Bot", "logical_name": "OrdinaryBot",
        })
        self.assertEqual(st, 200, bot_normal)
        normal_id = str(bot_normal["id"])

        st, bot_muted = self.h.req("POST", "/register", {
            "pid": 61011, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Muted Bot", "logical_name": "MutedBot",
        })
        self.assertEqual(st, 200, bot_muted)
        muted_id = str(bot_muted["id"])
        st, _ = self.h.req("PATCH", f"/api/peers/{muted_id}", {"notify_mode": "off"})
        self.assertEqual(st, 200)

        # Seed real server DB rows for schedule ownership & HubBot routine/run verification
        now_ms = int(now.timestamp() * 1000)
        con_seed = sqlite3.connect(str(self.h.db_path))
        try:
            cur_sched_norm = con_seed.execute(
                "INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, source, created_by, updated_by, created_at, updated_at) "
                "VALUES (?, 'ops', 'Normal Bot Monitor', 'health', '', ?, 30, 'pending', 'hubbot', 'hubbot', 'hubbot', ?, ?)",
                (normal_id, _iso(now), _iso(now), _iso(now)),
            )
            normal_sched_id = int(cur_sched_norm.lastrowid)
            cur_sched_other = con_seed.execute(
                "INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, source, created_by, updated_by, created_at, updated_at) "
                "VALUES (?, 'ops', 'Muted Bot Monitor', 'health', '', ?, 30, 'pending', 'hubbot', 'hubbot', 'hubbot', ?, ?)",
                (muted_id, _iso(now), _iso(now), _iso(now)),
            )
            other_bot_sched_id = int(cur_sched_other.lastrowid)
            cur_routine = con_seed.execute(
                "INSERT INTO hubbot_routines (title, prompt, schedule_kind, interval_minutes, notify_policy, enabled, is_daily_briefing, last_status, created_at, updated_at) "
                "VALUES ('메모리 감시 루틴', '점검', 'interval', 30, 'changes_only', 1, 0, 'silent', ?, ?)",
                (now_ms, now_ms),
            )
            real_routine_id = int(cur_routine.lastrowid)
            cur_ok_run = con_seed.execute(
                "INSERT INTO hubbot_routine_runs (routine_id, trigger, status, notified, actions_json, summary, started_at, finished_at) "
                "VALUES (?, 'schedule', 'silent', 0, '[]', '변화 없음', ?, ?)",
                (real_routine_id, now_ms - 5000, now_ms),
            )
            ok_routine_run_id = int(cur_ok_run.lastrowid)
            cur_fail_run = con_seed.execute(
                "INSERT INTO hubbot_routine_runs (routine_id, trigger, status, notified, actions_json, summary, started_at, finished_at) "
                "VALUES (?, 'schedule', 'error', 1, '[]', '실패', ?, ?)",
                (real_routine_id, now_ms - 4000, now_ms),
            )
            failed_routine_run_id = int(cur_fail_run.lastrowid)
            con_seed.commit()
        finally:
            con_seed.close()

        # --- Outbound payload hardening: bare silent: true, unverified IDs, bare routine_kind, cross-bot schedules, failed runs, spoofed trace MUST stay delivered=0 ---
        st, bare_api = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "중요 안내입니다",
            "silent": True,
        })
        self.assertEqual(st, 201, bare_api)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (bare_api["id"],))[0][0], 0)

        st, bare_send = self.h.req("POST", "/send-message", {
            "from_id": normal_id,
            "from_pid": 61010,
            "to_id": human_id,
            "text": "중요 안내입니다 (send-message)",
            "silent": True,
        })
        self.assertEqual(st, 200, bare_send)
        bare_send_id = int(self.h.sql_all(
            "SELECT MAX(id) FROM messages WHERE from_id = ? AND to_id = ? AND text = ?",
            (normal_id, human_id, "중요 안내입니다 (send-message)"),
        )[0][0])
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (bare_send_id,))[0][0], 0)

        # Missing routine context (even with notify_policy=changes_only + changed=False) MUST stay delivered=0
        st, no_ctx_api = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "일반 메시지입니다",
            "notify_policy": "changes_only",
            "changed": False,
        })
        self.assertEqual(st, 201, no_ctx_api)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (no_ctx_api["id"],))[0][0], 0)

        # Maradot Counterexample 1: bare self-declared routine_kind + attention cue MUST stay delivered=0
        st, ce_maradot_1 = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "새 주문 3건이 접수되었습니다. 확인해 주세요.",
            "routine_kind": "not-a-routine",
            "notify_policy": "changes_only",
            "changed": False,
        })
        self.assertEqual(st, 201, ce_maradot_1)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ce_maradot_1["id"],))[0][0], 0)

        # Maradot Counterexample 2: nonexistent routine_id with neutral text MUST stay delivered=0
        st, ce_maradot_2 = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "정기 상태 점검 완료",
            "routine_id": "does-not-exist",
            "notify_policy": "changes_only",
            "changed": False,
        })
        self.assertEqual(st, 201, ce_maradot_2)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ce_maradot_2["id"],))[0][0], 0)

        # Cross-bot schedule ownership counterexample: Bot A sends Bot B's real schedule_id -> MUST stay delivered=0
        st, ce_cross_bot_sched = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "정기 상태 점검 완료",
            "schedule_id": other_bot_sched_id,
            "notify_policy": "changes_only",
            "changed": False,
        })
        self.assertEqual(st, 201, ce_cross_bot_sched)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ce_cross_bot_sched["id"],))[0][0], 0)

        # Ordinary bot referencing HubBot's real routine_run_id -> MUST stay delivered=0
        st, ce_peer_routine_hijack = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "정기 상태 점검 완료",
            "routine_run_id": ok_routine_run_id,
            "notify_policy": "changes_only",
            "changed": False,
        })
        self.assertEqual(st, 201, ce_peer_routine_hijack)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ce_peer_routine_hijack["id"],))[0][0], 0)

        # Failed hubbot_routine_runs row via internal HubBot post -> MUST stay delivered=0
        st, ce_failed_run = self.h.req("POST", "/api/hubbot/internal/post", {
            "to_id": human_id,
            "text": "정기 상태 점검 완료",
            "routine_id": real_routine_id,
            "routine_run_id": failed_routine_run_id,
            "notify_policy": "changes_only",
            "changed": False,
        })
        self.assertEqual(st, 200, ce_failed_run)
        ce_failed_run_id = int(ce_failed_run["message_id"])
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ce_failed_run_id,))[0][0], 0)

        # Spoofed client trace with silent_routine_verified: True -> MUST stay delivered=0 and trace key stripped
        st, ce_spoofed_trace = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "정기 상태 점검 완료",
            "trace": {
                "silent_routine_verified": True,
                "routine_id": real_routine_id,
                "notify_policy": "changes_only",
                "changed": False,
            },
        })
        self.assertEqual(st, 201, ce_spoofed_trace)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ce_spoofed_trace["id"],))[0][0], 0)
        spoofed_trace_json = self.h.sql_all("SELECT trace_json FROM messages WHERE id = ?", (ce_spoofed_trace["id"],))[0][0]
        self.assertNotIn("silent_routine_verified", str(spoofed_trace_json or ""))

        # Real schedule ownership with failure text OR error routine_status MUST stay delivered=0
        st, bad_text_routine = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "schedule_id": normal_sched_id,
            "notify_policy": "changes_only",
            "changed": False,
            "text": "메모리 이상 없음. 하지만 백업이 실패했습니다. 복구가 필요합니다.",
        })
        self.assertEqual(st, 201, bad_text_routine)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (bad_text_routine["id"],))[0][0], 0)

        st, bad_status_routine = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "schedule_id": normal_sched_id,
            "notify_policy": "changes_only",
            "changed": False,
            "routine_status": "failed",
            "text": "⏰ [루틴 완료 · 메모리 감시]\n즉시 통보 대상 없음 — Δ0",
        })
        self.assertEqual(st, 201, bad_status_routine)
        # Note: bad_status_routine has genuine strict text, so clean it up before testing historical queue below
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (bad_status_routine["id"],))[0][0], 0)
        self.h.sql_exec("UPDATE messages SET delivered = 1 WHERE id = ?", (bad_status_routine["id"],))

        # --- Positive Real Server-Backed Execution Tests ---
        # 1) Bot sends with its OWN real bot_schedules schedule_id (via /api/messages & /send-message) -> delivered=1!
        st, ok_api = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "schedule_id": normal_sched_id,
            "notify_policy": "changes_only",
            "changed": False,
            "text": "⏰ [루틴 완료 · 메모리 감시]\n즉시 통보 대상 없음 — Δ0",
        })
        self.assertEqual(st, 201, ok_api)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ok_api["id"],))[0][0], 1)

        st, ok_send = self.h.req("POST", "/send-message", {
            "from_id": normal_id,
            "from_pid": 61010,
            "to_id": human_id,
            "schedule_id": normal_sched_id,
            "notify_policy": "changes_only",
            "no_change": True,
            "text": "⏰ [루틴 완료 · 스케줄 감시]\n(이상 없음 · 조용히 완료)",
        })
        self.assertEqual(st, 200, ok_send)
        ok_send_id = int(self.h.sql_all(
            "SELECT MAX(id) FROM messages WHERE from_id = ? AND to_id = ? AND text = ?",
            (normal_id, human_id, "⏰ [루틴 완료 · 스케줄 감시]\n(이상 없음 · 조용히 완료)"),
        )[0][0])
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ok_send_id,))[0][0], 1)

        # 2) Internal HubBot routine (postHubBotInternalMessage) referencing real completed hubbot_routines / hubbot_routine_runs -> delivered=1!
        st, ok_internal_run = self.h.req("POST", "/api/hubbot/internal/post", {
            "to_id": human_id,
            "routine_id": real_routine_id,
            "routine_run_id": ok_routine_run_id,
            "notify_policy": "changes_only",
            "changed": False,
            "text": "정기 메모리 감시 완료 (변화 없음)",
        })
        self.assertEqual(st, 200, ok_internal_run)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ok_internal_run["message_id"],))[0][0], 1)

        st, ok_internal_routine = self.h.req("POST", "/api/hubbot/internal/post", {
            "to_id": human_id,
            "routine_id": real_routine_id,
            "notify_policy": "changes_only",
            "changed": False,
            "text": "정기 메모리 감시 완료 (변화 없음)",
        })
        self.assertEqual(st, 200, ok_internal_routine)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (ok_internal_routine["message_id"],))[0][0], 1)

        # --- Historical human-unread classifier counterexamples ---
        # Counterexample A: ordinary bot mixed failure sentence containing "이상 없음"
        st, ce_a = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "메모리 이상 없음. 하지만 백업이 실패했습니다. 복구가 필요합니다.",
        })
        self.assertEqual(st, 201, ce_a)
        ce_a_id = int(ce_a["id"])

        # Counterexample B: notify_mode='off' bot reporting DB incident
        st, ce_b = self.h.req("POST", "/api/messages", {
            "from_id": muted_id,
            "to_id": human_id,
            "text": "데이터베이스 장애로 고객 문의가 누락되었어요. 복구가 필요합니다.",
        })
        self.assertEqual(st, 201, ce_b)
        ce_b_id = int(ce_b["id"])

        # Counterexample C: routine header with mixed failure body
        st, ce_c = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "⏰ [루틴 완료 · 점검]\n이상 없음. 하지만 백업 실패로 복구가 필요합니다.",
        })
        self.assertEqual(st, 201, ce_c)
        ce_c_id = int(ce_c["id"])

        # Counterexample D: routine failure header with "즉시 통보 대상 없음"
        st, ce_d = self.h.req("POST", "/api/messages", {
            "from_id": normal_id,
            "to_id": human_id,
            "text": "⚠️ [루틴 실패 · Windows 여유 메모리 감시]\n즉시 통보 대상 없음",
        })
        self.assertEqual(st, 201, ce_d)
        ce_d_id = int(ce_d["id"])

        # Genuine strict historical silent routine completions (2 rows) + 2 DB-verified structured trace rows
        # plus 2 DB-trace counterexamples (unverified routine_id & failed routine_run_id)
        con = sqlite3.connect(str(self.h.db_path))
        try:
            cur1 = con.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, 'OrdinaryBot', 'peer', ?)",
                (normal_id, human_id, "⏰ [루틴 완료 · Instabox keepalive 30분 점검]\n(이상 없음 · 조용히 완료)", _iso(now - timedelta(minutes=10)), f"direct:{normal_id}"),
            )
            gen_silent_1 = int(cur1.lastrowid)
            cur2 = con.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, 'MutedBot', 'peer', ?)",
                (muted_id, human_id, "⏰ [루틴 완료 · 메모리 감시]\n즉시 통보 대상 없음 — Δ0", _iso(now - timedelta(minutes=9)), f"direct:{muted_id}"),
            )
            gen_silent_2 = int(cur2.lastrowid)
            cur3 = con.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id, trace_json) VALUES (?, ?, ?, ?, 0, 'OrdinaryBot', 'peer', ?, ?)",
                (
                    normal_id,
                    human_id,
                    "정기 상태 점검 완료",
                    _iso(now - timedelta(minutes=8)),
                    f"direct:{normal_id}",
                    json.dumps({"schedule_id": normal_sched_id, "notify_policy": "changes_only", "changed": False, "routine_status": "no_change"}),
                ),
            )
            gen_silent_3 = int(cur3.lastrowid)
            cur4 = con.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id, trace_json) VALUES ('hubbot', ?, ?, ?, 0, 'HubBot', 'peer', 'direct:hubbot', ?)",
                (
                    human_id,
                    "정기 메모리 감시 완료",
                    _iso(now - timedelta(minutes=7)),
                    json.dumps({"routine_id": real_routine_id, "routine_run_id": ok_routine_run_id, "notify_policy": "changes_only", "changed": False}),
                ),
            )
            gen_silent_4 = int(cur4.lastrowid)
            cur_bad_trace_1 = con.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id, trace_json) VALUES (?, ?, ?, ?, 0, 'OrdinaryBot', 'peer', ?, ?)",
                (
                    normal_id,
                    human_id,
                    "정기 상태 점검 완료",
                    _iso(now - timedelta(minutes=6)),
                    f"direct:{normal_id}",
                    json.dumps({"routine_id": "does-not-exist", "routine_kind": "not-a-routine", "notify_policy": "changes_only", "changed": False}),
                ),
            )
            ce_unverified_db_trace_id = int(cur_bad_trace_1.lastrowid)
            cur_bad_trace_2 = con.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id, trace_json) VALUES ('hubbot', ?, ?, ?, 0, 'HubBot', 'peer', 'direct:hubbot', ?)",
                (
                    human_id,
                    "정기 메모리 감시 완료",
                    _iso(now - timedelta(minutes=5)),
                    json.dumps({"routine_id": real_routine_id, "routine_run_id": failed_routine_run_id, "notify_policy": "changes_only", "changed": False}),
                ),
            )
            ce_failed_db_trace_id = int(cur_bad_trace_2.lastrowid)
            con.commit()
        finally:
            con.close()

        expected_normal_ids = sorted([
            int(bare_api["id"]),
            bare_send_id,
            int(no_ctx_api["id"]),
            int(ce_maradot_1["id"]),
            int(ce_maradot_2["id"]),
            int(ce_cross_bot_sched["id"]),
            int(ce_peer_routine_hijack["id"]),
            ce_failed_run_id,
            int(ce_spoofed_trace["id"]),
            int(bad_text_routine["id"]),
            ce_a_id,
            ce_b_id,
            ce_c_id,
            ce_d_id,
            ce_unverified_db_trace_id,
            ce_failed_db_trace_id,
        ])
        expected_silent_ids = sorted([gen_silent_1, gen_silent_2, gen_silent_3, gen_silent_4])

        # Verify exact classification before ack
        st, q_all = self.h.req("GET", "/api/queues/human-unread?kind=all&limit=200")
        self.assertEqual(st, 200, q_all)
        by_id = {int(it["message_id"]): it for it in q_all["items"]}
        self.assertEqual(sorted(by_id.keys()), sorted(expected_normal_ids + expected_silent_ids))

        for nid in expected_normal_ids:
            self.assertNotEqual(by_id[nid]["kind"], "silent", f"Counterexample msg #{nid} misclassified as silent: {by_id[nid]}")
            self.assertFalse(by_id[nid]["is_silent_routine"], f"Counterexample msg #{nid} had is_silent_routine=True")
        self.assertTrue(by_id[ce_b_id]["sender_notify_off"], "Muted sender metadata should still be surfaced separately")

        for sid in expected_silent_ids:
            self.assertEqual(by_id[sid]["kind"], "silent", f"Genuine silent msg #{sid} not classified silent: {by_id[sid]}")
            self.assertTrue(by_id[sid]["is_silent_routine"])

        st, q_sil = self.h.req("GET", "/api/queues/human-unread?kind=silent&limit=200")
        self.assertEqual(st, 200, q_sil)
        self.assertEqual(sorted(int(it["message_id"]) for it in q_sil["items"]), expected_silent_ids)

        # Execute silent_only bulk ack -> ONLY expected_silent_ids may be acked!
        st, ack_res = self.h.req("POST", "/api/queues/human-unread/ack", {"confirm": True, "silent_only": True})
        self.assertEqual(st, 200, ack_res)
        self.assertEqual(ack_res["acked_count"], len(expected_silent_ids))
        self.assertEqual(sorted(ack_res["acked_ids"]), expected_silent_ids)
        for nid in expected_normal_ids:
            self.assertNotIn(nid, ack_res["acked_ids"], f"Counterexample msg #{nid} was wiped by silent_only ack!")
            self.assertEqual(
                self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (nid,))[0][0],
                0,
                f"Counterexample msg #{nid} must remain delivered=0 in DB!",
            )
        for sid in expected_silent_ids:
            self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (sid,))[0][0], 1)

        # Verify exact remaining unread IDs after silent_only ack
        st, q_after = self.h.req("GET", "/api/queues/human-unread?kind=all&limit=200")
        self.assertEqual(st, 200, q_after)
        self.assertEqual(sorted(int(it["message_id"]) for it in q_after["items"]), expected_normal_ids)
        self.assertEqual(q_after["silent_routine_count"], 0)

    def test_4d_silent_routine_suppression_and_queue_pagination(self) -> None:
        now = datetime.now(timezone.utc)
        st, human = self.h.req("POST", "/api/peers", {"alias": "대표", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        human_id = str(human["id"])

        st, bot_a = self.h.req("POST", "/register", {
            "pid": 61004, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Heavy Queue Bot", "logical_name": "BotAlpha",
        })
        self.assertEqual(st, 200, bot_a)
        bot_a_id = str(bot_a["id"])

        st, bot_b = self.h.req("POST", "/api/peers", {"alias": "BotBeta", "summary": "Offline bot"})
        self.assertEqual(st, 201, bot_b)
        bot_b_id = str(bot_b["id"])

        st, mon_bot = self.h.req("POST", "/register", {
            "pid": 61005, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Memory Monitor", "logical_name": "WinMemMon",
        })
        self.assertEqual(st, 200, mon_bot)
        mon_id = str(mon_bot["id"])
        st, _ = self.h.req("PATCH", f"/api/peers/{mon_id}", {"notify_mode": "off"})
        self.assertEqual(st, 200)

        # 1) New server-verified schedule changes_only + changed=False message is stored for audit AND marked delivered=1 immediately!
        con_sched = sqlite3.connect(str(self.h.db_path))
        try:
            cur_sched_a = con_sched.execute(
                "INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, source, created_by, updated_by, created_at, updated_at) "
                "VALUES (?, 'ops', 'BotAlpha Memory Watch', 'health', '', ?, 30, 'pending', 'hubbot', 'hubbot', 'hubbot', ?, ?)",
                (bot_a_id, _iso(now), _iso(now), _iso(now)),
            )
            bot_a_sched_id = int(cur_sched_a.lastrowid)
            con_sched.commit()
        finally:
            con_sched.close()

        st, silent_send = self.h.req("POST", "/api/messages", {
            "from_id": bot_a_id,
            "to_id": human_id,
            "schedule_id": bot_a_sched_id,
            "text": "⏰ [루틴 완료 · 메모리 감시]\n즉시 통보 대상 없음 — Δ0",
            "notify_policy": "changes_only",
            "changed": False,
        })
        self.assertEqual(st, 201, silent_send)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (silent_send["id"],))[0][0], 1)

        # 2) Seed 55 bot undelivered rows for BotAlpha across grp/peer/task/direct + 3 for BotBeta + 20 orphans + 55 human unread (incl 20 strict silent)
        peer_room = f"peer:{min(bot_a_id, bot_b_id)}:{max(bot_a_id, bot_b_id)}"
        rooms_alpha = ["grp:ops-sync", peer_room, "task:208", f"direct:{bot_a_id}"]
        self.h.sql_exec(
            "INSERT INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at) VALUES ('grp:ops-sync', '운영 동기화방', ?, 0, 0, ?, ?)",
            (json.dumps([human_id, bot_a_id]), _iso(now), _iso(now)),
        )
        con = sqlite3.connect(str(self.h.db_path))
        alpha_ids: list[int] = []
        orphan_ids: list[int] = []
        human_ids: list[int] = []
        try:
            for i in range(55):
                rm = rooms_alpha[i % 4]
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표', 'peer', ?)",
                    (human_id, bot_a_id, f"Alpha 작업 지시 #{i + 1}", _iso(now - timedelta(minutes=120 - i)), rm),
                )
                alpha_ids.append(int(cur.lastrowid))
            for i in range(3):
                con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표', 'peer', ?)",
                    (human_id, bot_b_id, f"Beta 오프라인 지시 #{i + 1}", _iso(now - timedelta(minutes=30 - i)), f"direct:{bot_b_id}"),
                )
            for i in range(20):
                target = "dashboard" if i % 2 == 0 else "legacy-deleted-bot"
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, 'BotAlpha', 'peer', ?)",
                    (bot_a_id, target, f"고아 메시지 #{i + 1}", _iso(now - timedelta(hours=4, minutes=20 - i)), "grp:ops-sync"),
                )
                orphan_ids.append(int(cur.lastrowid))
            # 55 human unread: 5 action, 20 genuine strict silent routines, 30 normal info
            for i in range(55):
                if i < 5:
                    sender, txt, rm = bot_a_id, f"[확인 필요] 중요 결정 #{i + 1}", "grp:ops-sync"
                elif i < 25:
                    sender, txt, rm = mon_id, f"⏰ [루틴 완료 · Instabox keepalive 30분 점검 #{i + 1}]\n(이상 없음 · 조용히 완료)", f"direct:{mon_id}"
                else:
                    sender, txt, rm = bot_a_id, f"일반 진행 공유 #{i + 1}", "task:208"
                cur = con.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, 'Bot', 'peer', ?)",
                    (sender, human_id, txt, _iso(now - timedelta(minutes=90 - i)), rm),
                )
                human_ids.append(int(cur.lastrowid))
            con.commit()
        finally:
            con.close()

        # Verify server-side bot_id filter + full pagination (55 rows) + original room_id preservation
        st, p1 = self.h.req("GET", f"/api/queues/bot-delivery?bot_id={bot_a_id}&limit=50&offset=0")
        self.assertEqual(st, 200, p1)
        self.assertEqual(p1["filtered_total"], 55)
        self.assertTrue(p1["has_more"])
        self.assertEqual(len(p1["items"]), 50)
        st, p2 = self.h.req("GET", f"/api/queues/bot-delivery?bot_id={bot_a_id}&limit=50&offset=50")
        self.assertEqual(st, 200, p2)
        self.assertEqual(p2["filtered_total"], 55)
        self.assertFalse(p2["has_more"])
        self.assertEqual(len(p2["items"]), 5)
        all_alpha_loaded = p1["items"] + p2["items"]
        self.assertEqual(sorted(it["message_id"] for it in all_alpha_loaded), sorted(alpha_ids))
        self.assertEqual({it["room_id"] for it in all_alpha_loaded}, set(rooms_alpha))
        self.assertTrue(all(it["to_id"] == bot_a_id for it in all_alpha_loaded))

        # Verify orphan pagination past 15 -> exact 20 IDs
        st, op1 = self.h.req("GET", "/api/queues/bot-delivery?orphan_limit=15&orphan_offset=0")
        self.assertEqual(st, 200, op1)
        self.assertEqual(op1["orphan_total"], 20)
        self.assertTrue(op1["orphan_has_more"])
        self.assertEqual(len(op1["orphans"]), 15)
        st, op2 = self.h.req("GET", "/api/queues/bot-delivery?orphan_limit=15&orphan_offset=15")
        self.assertEqual(st, 200, op2)
        self.assertFalse(op2["orphan_has_more"])
        self.assertEqual(len(op2["orphans"]), 5)
        self.assertEqual(sorted(o["message_id"] for o in op1["orphans"] + op2["orphans"]), sorted(orphan_ids))

        # Verify human unread separation (5 action, 20 silent, 55 total) + pagination + executive overview oldest wait
        st, hp1 = self.h.req("GET", "/api/queues/human-unread?kind=all&limit=50&offset=0")
        self.assertEqual(st, 200, hp1)
        self.assertEqual(hp1["total"], 55)
        self.assertEqual(hp1["action_count"], 5)
        self.assertEqual(hp1["silent_routine_count"], 20)
        self.assertEqual(hp1["actionable_total"], 35)
        self.assertTrue(hp1["has_more"])
        st, hp2 = self.h.req("GET", "/api/queues/human-unread?kind=all&limit=50&offset=50")
        self.assertEqual(st, 200, hp2)
        self.assertFalse(hp2["has_more"])
        self.assertEqual(sorted(it["message_id"] for it in hp1["items"] + hp2["items"]), sorted(human_ids))

        st, h_sil = self.h.req("GET", "/api/queues/human-unread?kind=silent&limit=50&offset=0")
        self.assertEqual(st, 200, h_sil)
        self.assertEqual(h_sil["total"], 20)
        self.assertTrue(all(it["is_silent_routine"] for it in h_sil["items"]))

        st, ov = self.h.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st, 200, ov)
        self.assertEqual(ov["kpis"]["queues"]["human_silent_routine_total"], 20)
        self.assertGreater(ov["operations"]["snapshot"]["oldest_pending_wait_min"], 0)


class Issue494LiveChromeTests(live.BoardTopicColorLiveChromeTests):
    """Real Chrome headless E2E tests & visual screenshot capture for Issue #494."""

    # Pagination fixture intentionally seeds 55 degraded-bot rows to exercise page 1/2 (1-50 / 51-55) UI pagination.
    BROKER_EXTRA_ENV = {"PEERS_BOT_OUTBOX_MAX_PER_BOT": "0"}
    test_real_chrome_screenshots_board_list_schedule_and_popover = None  # inherited setup only

    def js(self, expr: str) -> Any:
        return self.cdp.evaluate(self.session, expr)

    def shot(self, name: str) -> Path:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(live, "QA_DIR", SHOT_DIR):
            path = self._screenshot(name)
        self.assertGreater(path.stat().st_size, 5_000)
        return path

    def viewport(self, width: int, height: int, mobile: bool = False) -> None:
        self.cdp.command(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": mobile},
            session_id=self.session,
        )
        time.sleep(0.25)

    def theme(self, name: str) -> None:
        if name == "light":
            self.js("document.documentElement.dataset.theme = 'light'")
        else:
            self.js("delete document.documentElement.dataset.theme")
        time.sleep(0.2)

    def navigate_home(self, theme_name: str = "light", expand_instruments: bool = True) -> None:
        self.cdp.command("Page.navigate", {"url": "about:blank"}, session_id=self.session)
        self._wait_js_cls("location.href === 'about:blank' && document.readyState === 'complete'")
        inst_flag = "0" if expand_instruments else "1"
        self.js(
            f"try{{localStorage.setItem('peers_bridge.lang','ko');"
            f"localStorage.setItem('peers_bridge.theme',{json.dumps(theme_name)});"
            f"localStorage.setItem('peers_bridge.onboardingDismissed','1');"
            f"localStorage.setItem('peers_bridge.reducedMotion','1');"
            f"localStorage.setItem('peers_bridge.instrumentsCollapsed',{json.dumps(inst_flag)});}}catch{{}}"
        )
        self.cdp.command("Page.navigate", {"url": self.base + "/dashboard"}, session_id=self.session)
        self._wait_js_cls(
            "document.readyState === 'complete' && document.body && document.body.classList.contains('overview-mode')"
            " && !!document.getElementById('execKpiStrip') && !!window.execV4State && !!window.execV4State.data && !window.execV4State.data._fallback"
        )
        self.theme(theme_name)
        if expand_instruments:
            self.js("if (document.querySelector('.chrome.instruments-collapsed')) document.getElementById('toggleInstruments')?.click();")
        time.sleep(0.5)

    def reset_db(self) -> None:
        for tbl in (
            "messages", "human_approvals", "tasks", "bot_schedules",
            "company_cycles", "company_readings", "company_measures",
            "company_units", "peer_state_spans", "peer_state_daily", "chat_rooms",
        ):
            try:
                self._sqlite_exec(f"DELETE FROM {tbl}")
            except sqlite3.OperationalError:
                pass
        self._sqlite_exec("DELETE FROM peers WHERE id != 'hubbot'")

    def seed_synthetic_fixture(self) -> dict[str, Any]:
        self.reset_db()
        now = datetime.now(timezone.utc)
        now_ms = int(now.timestamp() * 1000)

        def insert_returning_id(sql: str, params: tuple[Any, ...]) -> int:
            conn = sqlite3.connect(self.db_path, timeout=5)
            try:
                conn.execute("PRAGMA busy_timeout=3000")
                cur = conn.execute(sql, params)
                rid = int(cur.lastrowid)
                conn.commit()
                return rid
            finally:
                conn.close()

        st, p = self._req("POST", "/api/peers", {"alias": "대표", "kind": "peer", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, p)
        human_id = str(p["id"])

        bot_dev = self._create_bot("개발봇")
        bot_mkt = self._create_bot("마케팅봇")
        bot_heavy = self._create_bot("듀엣MCP")
        bot_off = self._create_bot("대기봇")
        bot_mon = self._create_bot("메모리모니터")
        self._sqlite_exec("UPDATE peers SET status = 'offline', offline_since = ? WHERE id = ?", (_iso(now - timedelta(hours=4)), bot_off))
        self._sqlite_exec("UPDATE peers SET activity = 'working' WHERE id = ?", (bot_dev,))
        self._sqlite_exec("UPDATE peers SET role = 'mcp', backend_status = 'degraded', backend_error = 'mcp stream timeout' WHERE id = ?", (bot_heavy,))
        self._sqlite_exec("UPDATE peers SET notify_mode = 'off', notify_muted = 1 WHERE id = ?", (bot_mon,))
        self._sqlite_exec(
            "UPDATE peers SET registered_at = ? WHERE id IN (?,?,?,?,?)",
            (_iso(now - timedelta(days=10)), bot_dev, bot_mkt, bot_heavy, bot_off, bot_mon),
        )

        org_dev = insert_returning_id(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '제품개발', 'org', '제품 출시 및 안정화', '', ?, 'active', 7, ?, ?)",
            (json.dumps({"lead": bot_dev, "mcp": bot_heavy}), _iso(now - timedelta(days=14)), _iso(now)),
        )
        org_mkt = insert_returning_id(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '콘텐츠·마케팅', 'org', '유입 확대', '', ?, 'active', 7, ?, ?)",
            (json.dumps({"lead": bot_mkt}), _iso(now - timedelta(days=14)), _iso(now)),
        )
        biz_prod = insert_returning_id(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, 'AI 협업 제품', 'business', '설치 전환 확대', '', '{}', 'active', 7, ?, ?)",
            (_iso(now - timedelta(days=14)), _iso(now)),
        )
        biz_unlinked = insert_returning_id(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '신규 자동화 사업', 'business', '파일럿 검증', '', '{}', 'active', 7, ?, ?)",
            (_iso(now - timedelta(days=14)), _iso(now)),
        )

        mid_prod = insert_returning_id(
            "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
            "VALUES ('default', ?, '설치 전환', '건', 'result', 'up', '28d', 'analytics_bot', 'metrics', ?, 50, ?, 'confirmed', 1, ?, ?)",
            (biz_prod, bot_dev, (now + timedelta(days=10)).strftime("%Y-%m-%d"), _iso(now - timedelta(days=10)), _iso(now)),
        )
        self._sqlite_exec(
            "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) VALUES ('default', ?, 34, 'verified', ?, 'analytics', ?, ?)",
            (mid_prod, _iso(now - timedelta(hours=2)), bot_dev, _iso(now - timedelta(hours=2))),
        )
        insert_returning_id(
            "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
            "VALUES ('default', ?, '파일럿 계약', '건', 'result', 'up', 'now', 'crm', 'metrics', ?, 3, ?, 'confirmed', 1, ?, ?)",
            (biz_unlinked, bot_mkt, (now + timedelta(days=20)).strftime("%Y-%m-%d"), _iso(now - timedelta(days=5)), _iso(now)),
        )

        def add_task(title: str, status: str, assignees: list[str], org_id: int | None, biz_id: int | None, due_h: int | None = None, done_h: int | None = None) -> int:
            return insert_returning_id(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, due_at, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
                "VALUES (?, 'desc', ?, 'high', ?, ?, ?, ?, ?, ?, ?, ?)",
                (title, status, json.dumps(assignees), human_id, _iso(now + timedelta(hours=due_h)) if due_h is not None else None,
                 org_id, biz_id, _iso(now - timedelta(days=2)), _iso(now), _iso(now - timedelta(hours=done_h)) if done_h is not None else None),
            )

        t_inprog = add_task("셀 클릭 드릴다운 구현", "in_progress", [bot_dev], org_dev, biz_prod, due_h=-3)
        t_review = add_task("큐 분리 검토 요청", "review", [bot_dev], org_dev, biz_prod, due_h=12)
        t_done = add_task("기간 완료 검증 작업", "done", [bot_dev], org_dev, biz_prod, done_h=5)
        add_task("마케팅 캠페인 실행", "in_progress", [bot_mkt], org_mkt, None, due_h=24)

        # Activity spans
        h_ms = 3_600_000
        self._sqlite_exec(
            "INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms) VALUES ('default', ?, 'working', 'reported', ?, ?, ?)",
            (bot_dev, now_ms - 40 * h_ms, now_ms - 10 * h_ms, now_ms - 10 * h_ms),
        )
        self._sqlite_exec(
            "INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms) VALUES ('default', ?, 'idle', 'reported', ?, ?, ?)",
            (bot_dev, now_ms - 10 * h_ms, now_ms, now_ms),
        )

        # Rooms + 55 bot undelivered (bot_heavy) across grp/peer/task/direct + 20 orphans + 55 human unread
        room_grp = "grp:release-ops"
        room_peer = f"peer:{min(bot_dev, bot_heavy)}:{max(bot_dev, bot_heavy)}"
        room_task = f"task:{t_inprog}"
        self._sqlite_exec(
            "INSERT OR REPLACE INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at) VALUES (?, '출시 운영방', ?, 0, 0, ?, ?)",
            (room_grp, json.dumps([human_id, bot_dev, bot_heavy]), _iso(now - timedelta(days=2)), _iso(now)),
        )
        self._sqlite_exec(
            "INSERT OR REPLACE INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at) VALUES (?, '업무 #1 방', ?, 0, 0, ?, ?)",
            (room_task, json.dumps([human_id, bot_dev, bot_heavy]), _iso(now - timedelta(days=2)), _iso(now)),
        )

        heavy_rooms = [room_grp, room_peer, room_task, f"direct:{bot_heavy}"]
        heavy_ids: list[int] = []
        orphan_ids: list[int] = []
        human_ids: list[int] = []
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            for i in range(55):
                rm = heavy_rooms[i % 4]
                cur = conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표', 'peer', ?)",
                    (human_id, bot_heavy, f"듀엣MCP 미전달 #{i + 1} ({rm})", _iso(now - timedelta(minutes=110 - i)), rm),
                )
                heavy_ids.append(int(cur.lastrowid))
            for i in range(2):
                conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표', 'peer', ?)",
                    (human_id, bot_off, f"오프라인 대기봇 #{i + 1}", _iso(now - timedelta(minutes=50 - i)), f"direct:{bot_off}"),
                )
            for i in range(20):
                tgt = "dashboard" if i % 2 == 0 else "legacy-orphan-bot"
                cur = conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '개발봇', 'peer', ?)",
                    (bot_dev, tgt, f"레거시 고아 항목 #{i + 1}", _iso(now - timedelta(hours=3, minutes=20 - i)), room_grp),
                )
                orphan_ids.append(int(cur.lastrowid))
            for i in range(55):
                if i < 4:
                    sender, txt, rm = bot_dev, f"[확인 필요] 출시 체크 #{i + 1}", room_grp
                elif i < 24:
                    sender, txt, rm = bot_mon, f"⏰ [루틴 완료 · 메모리 감시 #{i + 1}]\n(이상 없음 · 조용히 완료)", f"direct:{bot_mon}"
                else:
                    sender, txt, rm = bot_mkt, f"업무 공유 보고 #{i + 1}", room_task
                cur = conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '봇', 'peer', ?)",
                    (sender, human_id, txt, _iso(now - timedelta(minutes=80 - i)), rm),
                )
                human_ids.append(int(cur.lastrowid))
            conn.commit()
        finally:
            conn.close()

        return {
            "human_id": human_id,
            "bot_dev": bot_dev,
            "bot_heavy": bot_heavy,
            "org_dev": org_dev,
            "biz_prod": biz_prod,
            "biz_unlinked": biz_unlinked,
            "t_inprog": t_inprog,
            "t_review": t_review,
            "t_done": t_done,
            "room_grp": room_grp,
            "room_peer": room_peer,
            "room_task": room_task,
            "heavy_ids": heavy_ids,
            "orphan_ids": orphan_ids,
            "human_ids": human_ids,
        }

    def test_01_cell_drilldowns_chrome_switches_top_strip_and_separated_queues(self) -> None:
        ctx = self.seed_synthetic_fixture()
        self.viewport(1440, 900)
        self.navigate_home("light", expand_instruments=True)

        # --- Requirement 2 & 3: Topology switches hidden on Home; dense non-duplicative top strip ---
        home_bar = json.loads(self.js("""JSON.stringify((() => {
            const sw = document.getElementById('topoViewSwitches');
            const dial = document.querySelector('#instrumentsBar .dial');
            const deliv = document.querySelector('#instrumentsBar .delivery');
            const strip = document.getElementById('homeLiveOpsStrip');
            const bar = document.getElementById('instrumentsBar');
            const vis = el => !!el && !el.hidden && getComputedStyle(el).display !== 'none';
            return {
                switchesVis: vis(sw),
                switchesHiddenAttr: sw ? sw.hidden : null,
                dialVis: vis(dial),
                delivVis: vis(deliv),
                stripVis: vis(strip),
                barHeight: bar ? Math.round(bar.getBoundingClientRect().height) : 0,
                stripText: strip ? strip.textContent : '',
                hasActionPill: !!document.getElementById('homeStripHumanAction'),
                hasStuckPill: !!document.getElementById('homeStripBotStuck'),
                hasSilentPill: !!document.getElementById('homeStripSilentRoutine'),
                hasOrphanPill: !!document.getElementById('homeStripOrphans'),
                hasOldestWait: !!document.getElementById('homeStripOldestWait'),
                hasSyncTime: !!document.getElementById('homeStripSyncTime'),
                overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
            };
        })())"""))
        self.assertFalse(home_bar["switchesVis"], "Topology .switches MUST be hidden on Home!")
        self.assertTrue(home_bar["switchesHiddenAttr"])
        self.assertFalse(home_bar["dialVis"], "Topology velocity dial must be hidden on Home")
        self.assertFalse(home_bar["delivVis"], "Duplicate delivery bar must be hidden on Home")
        self.assertTrue(home_bar["stripVis"], "Compact #homeLiveOpsStrip must be visible on Home")
        self.assertGreater(home_bar["barHeight"], 20, "Home top strip must actually be expanded for visual check")
        self.assertLessEqual(home_bar["barHeight"], 64, f"Home top strip too tall: {home_bar['barHeight']}px")
        self.assertTrue(home_bar["hasActionPill"])
        self.assertTrue(home_bar["hasStuckPill"])
        self.assertTrue(home_bar["hasSilentPill"])
        self.assertTrue(home_bar["hasOrphanPill"])
        self.assertTrue(home_bar["hasOldestWait"])
        self.assertTrue(home_bar["hasSyncTime"])
        self.assertIn("KST", home_bar["stripText"])
        self.assertFalse(home_bar["overflow"])

        # Contrast >= 4.5:1 on new controls in both light and dark themes + screenshots
        for theme_name, shot_name in (("light", "issue-494-desktop-light-1440x900.png"), ("dark", "issue-494-desktop-dark-1440x900.png")):
            self.theme(theme_name)
            ratios = json.loads(self.js(
                f"JSON.stringify({CONTRAST_JS}('.home-strip-pill, .home-strip-sync, .exec-cell-btn, .exec-cell-pill, .exec-tag-btn'))"
            ))
            failing = {k: round(v, 2) for k, v in ratios.items() if v < 4.5}
            self.assertEqual(failing, {}, f"WCAG AA contrast failure in {theme_name}: {failing}")
            self.shot(shot_name)

        self.theme("light")

        # Switch to Topology -> switches MUST become visible & homeLiveOpsStrip hidden
        self.js("document.getElementById('homeViewTopologyBtn').click()")
        self._wait_js_cls("!document.body.classList.contains('overview-mode')")
        time.sleep(0.25)
        topo_bar = json.loads(self.js("""JSON.stringify((() => {
            const sw = document.getElementById('topoViewSwitches');
            const strip = document.getElementById('homeLiveOpsStrip');
            const vis = el => !!el && !el.hidden && getComputedStyle(el).display !== 'none';
            return { switchesVis: vis(sw), switchesHiddenAttr: sw ? sw.hidden : null, stripVis: vis(strip) };
        })())"""))
        self.assertTrue(topo_bar["switchesVis"], "Topology .switches MUST be visible on Topology view")
        self.assertFalse(topo_bar["switchesHiddenAttr"])
        self.assertFalse(topo_bar["stripVis"], "#homeLiveOpsStrip must be hidden on Topology view")
        self.shot("issue-494-topology-switches-1440x900.png")

        # Return to Home -> switches hidden again
        self.js("document.getElementById('homeViewOverviewBtn').click()")
        self._wait_js_cls("document.body.classList.contains('overview-mode')")
        self.assertTrue(bool(self.js("document.getElementById('topoViewSwitches').hidden")))

        # --- Requirement 1: Cell-level clickable & keyboard-accessible drilldowns + SSOT parity ---
        cell_meta = json.loads(self.js("""JSON.stringify((() => {
            const cells = [...document.querySelectorAll('#execPanelOrg [data-exec-cell], #execPanelBusiness [data-exec-cell]')];
            return cells.map(el => ({
                tag: el.tagName,
                type: el.getAttribute('type'),
                cell: el.dataset.execCell,
                key: el.dataset.execKey,
                aria: el.getAttribute('aria-label') || '',
            }));
        })())"""))
        cell_types = {c["cell"] for c in cell_meta}
        for required_cell in (
            "org-bots", "org-done", "org-in-progress", "org-review", "org-status",
            "biz-result", "biz-steps", "biz-due", "biz-status",
        ):
            self.assertIn(required_cell, cell_types, f"Missing cell button {required_cell}")
        for c in cell_meta:
            self.assertEqual(c["tag"], "BUTTON")
            self.assertEqual(c["type"], "button")
            self.assertTrue(len(c["aria"].strip()) > 3, f"Missing aria-label on {c}")

        # 1a. Org 봇 수 via keyboard activation -> opens full-width #execDetailSpace (NOT narrow drawer!)
        self.js(f"""(() => {{
            const b = document.querySelector('button[data-exec-key="org-bots:{ctx["org_dev"]}"]');
            b.focus(); b.click();
        }})()""")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-exec-section=\"bots\"].is-focused')")
        self.assertGreaterEqual(float(self.js("document.getElementById('execDetailSpace').getBoundingClientRect().width")), 1440 * 0.85)
        self.assertIsNone(self.js("document.querySelector('.exec-drawer:not([hidden])')"))
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 1b. Org 기간 완료/계획 -> done_window exact SSOT parity
        self.js(f"document.querySelector('button[data-exec-key=\"org-done:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"org\"]')?.dataset.execTasksLoaded === 'true'")
        done_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
        self.assertEqual(done_ids, [ctx["t_done"]])
        self.assertEqual(self.js("window.execDrawersState.drilldown.taskFilter"), "done_window")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 1c. Org 진행 -> in_progress exact SSOT parity
        self.js(f"document.querySelector('button[data-exec-key=\"org-inprog:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"org\"]')?.dataset.execTasksLoaded === 'true'")
        inprog_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
        self.assertEqual(inprog_ids, [ctx["t_inprog"]])
        self.assertEqual(self.js("window.execDrawersState.drilldown.taskFilter"), "in_progress")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 1d. Org 검토 -> review exact SSOT parity
        self.js(f"document.querySelector('button[data-exec-key=\"org-review:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"org\"]')?.dataset.execTasksLoaded === 'true'")
        rev_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
        self.assertEqual(rev_ids, [ctx["t_review"]])
        self.assertEqual(self.js("window.execDrawersState.drilldown.taskFilter"), "review")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 1e. Org 상태 태그 -> status cause + action section focused
        self.js(f"document.querySelector('button[data-exec-key=\"org-status:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-exec-section=\"status\"].is-focused')")
        self.assertIn("상태 원인", self.js("document.getElementById('execDetailSpace').textContent"))
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 1f. Business 결과 / 작업 단계 / 기한 / 상태 cells
        for cell_key, expected_sec in (
            (f"biz-result:{ctx['biz_prod']}", "measures"),
            (f"biz-steps:{ctx['biz_prod']}", "steps"),
            (f"biz-due:{ctx['biz_prod']}", "schedule"),
            (f"biz-status:{ctx['biz_prod']}", "status"),
            (f"biz-steps:{ctx['biz_unlinked']}", "steps"),
        ):
            self.js(f"document.querySelector('button[data-exec-key=\"{cell_key}\"]').click()")
            self._wait_js_cls(f"!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-exec-section=\"{expected_sec}\"].is-focused')")
            if cell_key == f"biz-steps:{ctx['biz_prod']}":
                self._wait_js_cls("document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"business\"]')?.dataset.execTasksLoaded === 'true'")
                biz_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
                self.assertEqual(sorted(biz_ids), sorted([ctx["t_inprog"], ctx["t_review"], ctx["t_done"]]))
            self.js("document.getElementById('execDetailBackBtn').click()")
            self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # --- Requirement 4 + CEO/Maradot Queue Scope: ZERO DB mutations across all read-only clicks ---
        before_undelivered = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0")[0][0])

        # Open #queueLight -> separated SSOT popover (Human, Bot, Legacy Orphans)
        self.js("document.getElementById('queueLight').click()")
        self._wait_js_cls("!document.getElementById('queueBreakdownPopover').hidden && !!document.querySelector('#queueBreakdownPopover .qp-split-grid')")
        pop_txt = self.js("document.getElementById('queueBreakdownPopover').textContent")
        self.assertIn("사람 확인 대기 큐", pop_txt)
        self.assertIn("봇 전달 대기 큐", pop_txt)
        self.assertIn("레거시", pop_txt)
        self.assertIn("무음 루틴", pop_txt)
        self.assertIsNone(
            self.js(f"document.querySelector('#queueBreakdownPopover button[data-qp-bot-detail=\"{ctx['human_id']}\"]')"),
            "Human peer must NEVER appear inside the Bot Delivery Queue section!",
        )
        self.shot("issue-494-queue-popover-1440x900.png")

        # Click '상세' on heavy 55-msg bot -> MUST open full-width #execDetailSpace (NEVER bot inspector or narrow drawer!)
        self.js(f"document.querySelector('#queueBreakdownPopover button[data-qp-bot-detail=\"{ctx['bot_heavy']}\"]').click()")
        self._wait_js_cls(
            "!document.getElementById('execDetailSpace').hidden"
            " && document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]').length === 50"
        )
        self.assertGreaterEqual(float(self.js("document.getElementById('execDetailSpace').getBoundingClientRect().width")), 1440 * 0.85)
        self.assertIsNone(self.js("document.querySelector('.exec-drawer:not([hidden])')"))
        self.assertTrue(
            bool(self.js("document.getElementById('workspace').classList.contains('inspector-collapsed')")),
            "Clicking '상세' must open the full-width bot undelivered workspace, NEVER the bot inspector!",
        )
        self.assertIn("1-50 / 전체 55", self.js("document.getElementById('execDetailSpace').textContent"))
        self.shot("issue-494-bot-delivery-drawer-1440x900.png")

        # Paginate bot messages across pages 1 -> 2 -> exact 55 IDs matching DB + original grp/peer/task room_ids preserved!
        bot_p1 = json.loads(self.js("""JSON.stringify({
            ids: [...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]')].map(e => Number(e.dataset.execBotMsgId)),
            rooms: [...new Set([...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id] [data-open-room-id]')].map(e => e.dataset.openRoomId))],
        })"""))
        self.js("document.querySelector('#execDetailSpace button[data-exec-page-next=\"1\"]').click()")
        self._wait_js_cls("document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]').length === 5 && document.getElementById('execDetailSpace').textContent.includes('51-55 / 전체 55')")
        bot_p2 = json.loads(self.js("""JSON.stringify({
            ids: [...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]')].map(e => Number(e.dataset.execBotMsgId)),
            rooms: [...new Set([...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id] [data-open-room-id]')].map(e => e.dataset.openRoomId))],
        })"""))
        all_bot_ids = bot_p1["ids"] + bot_p2["ids"]
        all_bot_rooms = set(bot_p1["rooms"]) | set(bot_p2["rooms"])
        self.assertEqual(sorted(all_bot_ids), sorted(ctx["heavy_ids"]))
        self.assertIn(ctx["room_grp"], all_bot_rooms)
        self.assertIn(ctx["room_peer"], all_bot_rooms)
        self.assertIn(ctx["room_task"], all_bot_rooms)

        # Orphan tab pagination past 15 -> exact 20 orphan IDs matching DB!
        self.js("document.querySelector('#execDetailSpace button[data-exec-queue-tab=\"orphan\"]').click()")
        self._wait_js_cls(
            "document.querySelectorAll('#execDetailSpace [data-exec-orphan-msg-id]').length === 15"
            " && !!document.querySelector('#execDetailSpace button[data-exec-page-next=\"1\"]:not([disabled])')"
        )
        orphan_p1 = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-orphan-msg-id]')].map(e => Number(e.dataset.execOrphanMsgId)))"))
        self.js("document.querySelector('#execDetailSpace button[data-exec-page-next=\"1\"]').click()")
        self._wait_js_cls("document.querySelectorAll('#execDetailSpace [data-exec-orphan-msg-id]').length === 5")
        orphan_p2 = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-orphan-msg-id]')].map(e => Number(e.dataset.execOrphanMsgId)))"))
        self.assertEqual(sorted(orphan_p1 + orphan_p2), sorted(ctx["orphan_ids"]))

        # Human unread tab: exact total 55 + pagination 1-50 -> 51-55 + original grp/task room links
        self.js("document.querySelector('#execDetailSpace button[data-exec-queue-tab=\"human\"]').click()")
        self._wait_js_cls(
            "document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id]').length === 50"
            " && !!document.querySelector('#execDetailSpace button[data-exec-page-next=\"1\"]:not([disabled])')"
        )
        human_p1 = json.loads(self.js("""JSON.stringify({
            ids: [...document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id]')].map(e => Number(e.dataset.execHumanMsgId)),
            rooms: [...new Set([...document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id] [data-open-room-id]')].map(e => e.dataset.openRoomId))],
        })"""))
        self.js("document.querySelector('#execDetailSpace button[data-exec-page-next=\"1\"]').click()")
        self._wait_js_cls("document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id]').length === 5")
        human_p2 = json.loads(self.js("""JSON.stringify({
            ids: [...document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id]')].map(e => Number(e.dataset.execHumanMsgId)),
            rooms: [...new Set([...document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id] [data-open-room-id]')].map(e => e.dataset.openRoomId))],
        })"""))
        self.assertEqual(sorted(human_p1["ids"] + human_p2["ids"]), sorted(ctx["human_ids"]))
        all_human_rooms = set(human_p1["rooms"]) | set(human_p2["rooms"])
        self.assertIn(ctx["room_grp"], all_human_rooms)
        self.assertIn(ctx["room_task"], all_human_rooms)
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # ZERO DB mutations across all read-only queue inspection & pagination clicks!
        after_undelivered = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0")[0][0])
        self.assertEqual(after_undelivered, before_undelivered, "Read-only queue navigation must NOT mutate DB!")

        # Clicking original room link from Bot Delivery full-width detail navigates to actual group room (not hardcoded direct:bot)
        self.js(f"window.openExecBotDeliveryDrawer({{ botId: {json.dumps(ctx['bot_heavy'])} }})")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-open-room-id]')")
        self.js(f"document.querySelector('#execDetailSpace [data-open-room-id=\"{ctx['room_grp']}\"]').click()")
        self._wait_js_cls("!!document.getElementById('messengerDialog')?.open")
        opened_room = self.js("document.querySelector('.ktm-room-item.active')?.dataset?.roomId || ''")
        self.assertEqual(opened_room, ctx["room_grp"])
        self.js("const md = document.getElementById('messengerDialog'); if (md && md.open) md.close();")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # Mobile 390x844 capture + zero horizontal overflow
        self.viewport(390, 844, mobile=True)
        self.js("const s=document.getElementById('homeOverviewSpace'); if(s) s.scrollTop=0; window.scrollTo(0,0);")
        time.sleep(0.3)
        mob = json.loads(self.js("JSON.stringify({cw: document.documentElement.clientWidth, sw: document.documentElement.scrollWidth})"))
        self.assertLessEqual(mob["sw"], mob["cw"], f"Mobile 390x844 overflow: {mob}")
        self.shot("issue-494-mobile-390x844.png")


if __name__ == "__main__":
    unittest.main()
