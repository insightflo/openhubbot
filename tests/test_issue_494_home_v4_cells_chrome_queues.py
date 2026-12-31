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
   (b) Online bot read-ack (`GET /api/messages` & `POST /list-room-messages` for peer token
       without breaking admin/dashboard read-only queries)
   (c) Silent routine logs (`notify_policy='changes_only'` no-change suppression +
       historical silent routine separation in `GET /api/queues/human-unread`).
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

        # 3) HubBot-requested approval decided -> receipt to 'hubbot' MUST NOT stay delivered=0
        st, ap3 = self.h.req("POST", "/api/approvals", {
            "requester_id": "hubbot",
            "title": "허브봇 자체 승인 테스트",
            "summary": "허브봇 영수증이 delivered=0으로 남지 않아야 함",
        })
        self.assertEqual(st, 201, ap3)
        ap3_id = int(ap3["approval"]["id"])
        st, dec3 = self.h.req_as_person("POST", f"/api/approvals/{ap3_id}/decide", {"decision": "approved", "decided_by": "dashboard"})
        self.assertEqual(st, 200, dec3)
        undelivered_virtual = self.h.sql_all(
            "SELECT id, to_id FROM messages WHERE delivered = 0 AND to_id IN ('dashboard', 'hubbot')",
        )
        self.assertEqual(undelivered_virtual, [], f"virtual targets leaked undelivered rows: {undelivered_virtual}")

    def test_4b_online_bot_read_ack_without_breaking_admin_readonly(self) -> None:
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

        # Send 2 messages to DuetMCP in direct room + 1 in a group room + 1 to OtherBot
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

        # 1) Admin (hub token) & person cookie GET /api/messages MUST remain strictly read-only!
        st, _ = self.h.req("GET", f"/api/messages?room_id=direct:{bot_id}")
        self.assertEqual(st, 200)
        st, _ = self.h.req_as_person("GET", f"/api/messages?room_id={room_grp}")
        self.assertEqual(st, 200)
        self.assertEqual(
            self.h.sql_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (bot_id,))[0][0],
            2,
            "Admin/dashboard GET /api/messages must NEVER mutate delivered",
        )

        # 2) Bot reading with peek=1 MUST remain read-only
        st, _ = self.h.req("GET", f"/api/messages?room_id=direct:{bot_id}&peek=1", token=bot_token)
        self.assertEqual(st, 200)
        self.assertEqual(
            self.h.sql_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (bot_id,))[0][0],
            2,
        )

        # 3) Bot reading its direct room via GET /api/messages auto-acks its own message idempotently
        st, res_direct = self.h.req("GET", f"/api/messages?room_id=direct:{bot_id}", token=bot_token)
        self.assertEqual(st, 200, res_direct)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m1["id"],))[0][0], 1)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m2["id"],))[0][0], 0)

        # 4) Bot reading group room via POST /list-room-messages auto-acks ONLY its own message, leaving OtherBot untouched!
        st, res_grp = self.h.req("POST", "/list-room-messages", {"room_id": room_grp}, token=bot_token)
        self.assertEqual(st, 200, res_grp)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m2["id"],))[0][0], 1)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (m3["id"],))[0][0], 0)

        # 5) Re-reading is idempotent (HTTP 200, still delivered=1)
        st, _ = self.h.req("GET", f"/api/messages?room_id=direct:{bot_id}", token=bot_token)
        self.assertEqual(st, 200)

    def test_4c_silent_routine_suppression_and_queue_pagination(self) -> None:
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

        # 1) New changes_only + changed=False message is stored for audit AND marked delivered=1 immediately!
        st, silent_send = self.h.req("POST", "/api/messages", {
            "from_id": bot_a_id,
            "to_id": human_id,
            "text": "메모리 모니터링 정상 (변동 없음)",
            "notify_policy": "changes_only",
            "changed": False,
        })
        self.assertEqual(st, 201, silent_send)
        self.assertEqual(self.h.sql_all("SELECT delivered FROM messages WHERE id = ?", (silent_send["id"],))[0][0], 1)

        # 2) Seed 55 bot undelivered rows for BotAlpha across grp/peer/task/direct + 3 for BotBeta + 20 orphans + 55 human unread (incl silent)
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
            # 55 human unread: 5 action, 30 normal info, 20 silent routine (from muted WinMemMon / keepalive)
            for i in range(55):
                if i < 5:
                    sender, txt, rm = bot_a_id, f"[확인 필요] 중요 결정 #{i + 1}", "grp:ops-sync"
                elif i < 25:
                    sender, txt, rm = mon_id, f"Instabox keepalive OK #{i + 1}", f"direct:{mon_id}"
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
                    sender, txt, rm = bot_mon, f"메모리 keepalive 정상 #{i + 1}", f"direct:{bot_mon}"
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

        # 1a. Org 봇 수 via keyboard activation
        self.js(f"""(() => {{
            const b = document.querySelector('button[data-exec-key="org-bots:{ctx["org_dev"]}"]');
            b.focus(); b.click();
        }})()""")
        self._wait_js_cls("!document.getElementById('execDrilldownDrawer').hidden && !!document.querySelector('#execDrilldownDrawer [data-exec-section=\"bots\"].is-focused')")
        self.js("document.getElementById('execDrilldownClose').click()")
        self._wait_js_cls("document.getElementById('execDrilldownDrawer').hidden")

        # 1b. Org 기간 완료/계획 -> done_window exact SSOT parity
        self.js(f"document.querySelector('button[data-exec-key=\"org-done:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDrilldownDrawer').hidden && document.querySelector('#execDrilldownDrawer [data-exec-tasks-scope=\"org\"]')?.dataset.execTasksLoaded === 'true'")
        done_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDrilldownDrawer [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
        self.assertEqual(done_ids, [ctx["t_done"]])
        self.assertEqual(self.js("window.execDrawersState.drilldown.taskFilter"), "done_window")
        self.js("document.getElementById('execDrilldownClose').click()")
        self._wait_js_cls("document.getElementById('execDrilldownDrawer').hidden")

        # 1c. Org 진행 -> in_progress exact SSOT parity
        self.js(f"document.querySelector('button[data-exec-key=\"org-inprog:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDrilldownDrawer').hidden && document.querySelector('#execDrilldownDrawer [data-exec-tasks-scope=\"org\"]')?.dataset.execTasksLoaded === 'true'")
        inprog_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDrilldownDrawer [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
        self.assertEqual(inprog_ids, [ctx["t_inprog"]])
        self.assertEqual(self.js("window.execDrawersState.drilldown.taskFilter"), "in_progress")
        self.js("document.getElementById('execDrilldownClose').click()")
        self._wait_js_cls("document.getElementById('execDrilldownDrawer').hidden")

        # 1d. Org 검토 -> review exact SSOT parity
        self.js(f"document.querySelector('button[data-exec-key=\"org-review:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDrilldownDrawer').hidden && document.querySelector('#execDrilldownDrawer [data-exec-tasks-scope=\"org\"]')?.dataset.execTasksLoaded === 'true'")
        rev_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDrilldownDrawer [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
        self.assertEqual(rev_ids, [ctx["t_review"]])
        self.assertEqual(self.js("window.execDrawersState.drilldown.taskFilter"), "review")
        self.js("document.getElementById('execDrilldownClose').click()")
        self._wait_js_cls("document.getElementById('execDrilldownDrawer').hidden")

        # 1e. Org 상태 태그 -> status cause + action section focused
        self.js(f"document.querySelector('button[data-exec-key=\"org-status:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDrilldownDrawer').hidden && !!document.querySelector('#execDrilldownDrawer [data-exec-section=\"status\"].is-focused')")
        self.assertIn("상태 원인", self.js("document.getElementById('execDrilldownDrawer').textContent"))
        self.js("document.getElementById('execDrilldownClose').click()")
        self._wait_js_cls("document.getElementById('execDrilldownDrawer').hidden")

        # 1f. Business 결과 / 작업 단계 / 기한 / 상태 cells
        for cell_key, expected_sec in (
            (f"biz-result:{ctx['biz_prod']}", "measures"),
            (f"biz-steps:{ctx['biz_prod']}", "steps"),
            (f"biz-due:{ctx['biz_prod']}", "schedule"),
            (f"biz-status:{ctx['biz_prod']}", "status"),
            (f"biz-steps:{ctx['biz_unlinked']}", "steps"),
        ):
            self.js(f"document.querySelector('button[data-exec-key=\"{cell_key}\"]').click()")
            self._wait_js_cls(f"!document.getElementById('execDrilldownDrawer').hidden && !!document.querySelector('#execDrilldownDrawer [data-exec-section=\"{expected_sec}\"].is-focused')")
            if cell_key == f"biz-steps:{ctx['biz_prod']}":
                self._wait_js_cls("document.querySelector('#execDrilldownDrawer [data-exec-tasks-scope=\"business\"]')?.dataset.execTasksLoaded === 'true'")
                biz_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDrilldownDrawer [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
                self.assertEqual(sorted(biz_ids), sorted([ctx["t_inprog"], ctx["t_review"], ctx["t_done"]]))
            self.js("document.getElementById('execDrilldownClose').click()")
            self._wait_js_cls("document.getElementById('execDrilldownDrawer').hidden")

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

        # Click '상세' on heavy 55-msg bot -> MUST open #execBotDeliveryDrawer (NEVER bot inspector!)
        self.js(f"document.querySelector('#queueBreakdownPopover button[data-qp-bot-detail=\"{ctx['bot_heavy']}\"]').click()")
        self._wait_js_cls(
            "!document.getElementById('execBotDeliveryDrawer').hidden"
            " && document.querySelectorAll('#execBotDeliveryDrawer [data-exec-bot-msg-id]').length === 50"
        )
        self.assertTrue(
            bool(self.js("document.getElementById('workspace').classList.contains('inspector-collapsed')")),
            "Clicking '상세' must open the bot undelivered message drawer, NEVER the bot inspector!",
        )
        self.assertIn("50 / 전체 55", self.js("document.getElementById('execBotDeliveryDrawer').textContent"))
        self.shot("issue-494-bot-delivery-drawer-1440x900.png")

        # Paginate bot messages past 50 -> exact 55 IDs matching DB + original grp/peer/task room_ids preserved!
        self.js("document.querySelector('#execBotDeliveryDrawer button[data-exec-bot-load-more=\"1\"]').click()")
        self._wait_js_cls("document.querySelectorAll('#execBotDeliveryDrawer [data-exec-bot-msg-id]').length === 55")
        bot_ui_info = json.loads(self.js("""JSON.stringify({
            ids: [...document.querySelectorAll('#execBotDeliveryDrawer [data-exec-bot-msg-id]')].map(e => Number(e.dataset.execBotMsgId)),
            rooms: [...new Set([...document.querySelectorAll('#execBotDeliveryDrawer [data-exec-bot-msg-id] [data-open-room-id]')].map(e => e.dataset.openRoomId))],
        })"""))
        self.assertEqual(sorted(bot_ui_info["ids"]), sorted(ctx["heavy_ids"]))
        self.assertIn(ctx["room_grp"], bot_ui_info["rooms"])
        self.assertIn(ctx["room_peer"], bot_ui_info["rooms"])
        self.assertIn(ctx["room_task"], bot_ui_info["rooms"])

        # Orphan pagination past 15 -> exact 20 orphan IDs matching DB!
        self.assertEqual(
            int(self.js("document.querySelectorAll('#execBotDeliveryDrawer [data-exec-orphan-msg-id]').length")),
            15,
        )
        self.js("document.querySelector('#execBotDeliveryDrawer details.exec-orphan-details').open = true")
        self.js("document.querySelector('#execBotDeliveryDrawer button[data-exec-orphan-load-more=\"1\"]').click()")
        self._wait_js_cls("document.querySelectorAll('#execBotDeliveryDrawer [data-exec-orphan-msg-id]').length === 20")
        orphan_ui_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execBotDeliveryDrawer [data-exec-orphan-msg-id]')].map(e => Number(e.dataset.execOrphanMsgId)))"))
        self.assertEqual(sorted(orphan_ui_ids), sorted(ctx["orphan_ids"]))

        # Human unread drawer: exact total 55 + pagination 50 -> 55 + original grp/task room links
        self.js("document.getElementById('execBotDeliveryClose').click()")
        self._wait_js_cls("document.getElementById('execBotDeliveryDrawer').hidden")
        self.js("document.getElementById('queueLight').click()")
        self._wait_js_cls("!document.getElementById('queueBreakdownPopover').hidden")
        self.js("document.querySelector('#queueBreakdownPopover button[data-qp-action=\"human-queue\"]').click()")
        self._wait_js_cls(
            "!document.getElementById('execHumanUnreadDrawer').hidden"
            " && document.querySelectorAll('#execHumanUnreadDrawer [data-exec-human-msg-id]').length === 50"
        )
        self.js("document.querySelector('#execHumanUnreadDrawer button[data-exec-human-load-more=\"1\"]').click()")
        self._wait_js_cls("document.querySelectorAll('#execHumanUnreadDrawer [data-exec-human-msg-id]').length === 55")
        human_ui_info = json.loads(self.js("""JSON.stringify({
            ids: [...document.querySelectorAll('#execHumanUnreadDrawer [data-exec-human-msg-id]')].map(e => Number(e.dataset.execHumanMsgId)),
            rooms: [...new Set([...document.querySelectorAll('#execHumanUnreadDrawer [data-exec-human-msg-id] [data-open-room-id]')].map(e => e.dataset.openRoomId))],
        })"""))
        self.assertEqual(sorted(human_ui_info["ids"]), sorted(ctx["human_ids"]))
        self.assertIn(ctx["room_grp"], human_ui_info["rooms"])
        self.assertIn(ctx["room_task"], human_ui_info["rooms"])
        self.js("document.getElementById('execHumanUnreadClose').click()")
        self._wait_js_cls("document.getElementById('execHumanUnreadDrawer').hidden")

        # ZERO DB mutations across all read-only queue inspection & pagination clicks!
        after_undelivered = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0")[0][0])
        self.assertEqual(after_undelivered, before_undelivered, "Read-only queue navigation must NOT mutate DB!")

        # Clicking original room link from Bot Delivery drawer navigates to actual group room (not hardcoded direct:bot)
        self.js(f"window.openExecBotDeliveryDrawer({{ botId: {json.dumps(ctx['bot_heavy'])} }})")
        self._wait_js_cls("!document.getElementById('execBotDeliveryDrawer').hidden && !!document.querySelector('#execBotDeliveryDrawer [data-open-room-id]')")
        self.js(f"document.querySelector('#execBotDeliveryDrawer [data-open-room-id=\"{ctx['room_grp']}\"]').click()")
        self._wait_js_cls("document.getElementById('execBotDeliveryDrawer').hidden && !!document.getElementById('messengerDialog')?.open")
        opened_room = self.js("document.querySelector('.ktm-room-item.active')?.dataset?.roomId || ''")
        self.assertEqual(opened_room, ctx["room_grp"])
        self.js("const md = document.getElementById('messengerDialog'); if (md && md.open) md.close();")

        # Mobile 390x844 capture + zero horizontal overflow
        self.viewport(390, 844, mobile=True)
        self.js("const s=document.getElementById('homeOverviewSpace'); if(s) s.scrollTop=0; window.scrollTo(0,0);")
        time.sleep(0.3)
        mob = json.loads(self.js("JSON.stringify({cw: document.documentElement.clientWidth, sw: document.documentElement.scrollWidth})"))
        self.assertLessEqual(mob["sw"], mob["cw"], f"Mobile 390x844 overflow: {mob}")
        self.shot("issue-494-mobile-390x844.png")


if __name__ == "__main__":
    unittest.main()
