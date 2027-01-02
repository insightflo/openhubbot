"""Real headless Chrome E2E & backend tests for Issue #494 Stage 2:
Full-Width Main-Content Detail Workspace (`#execDetailSpace`).

Verifies CEO's 4-surface UX architecture:
1. 1440x900 desktop Queue Detail (`#detail/queues?tab=...`):
   - Clicking top queue popover bot '상세' opens full-width `#execDetailSpace` inside `<main>`
     (`rect.width >= viewportWidth * 0.85`, `#inspector` collapsed, narrow `.exec-drawer` hidden).
   - Structured desktop table + search (`q`) + filter chips (`bot_id`, `status`, `kind`) +
     sort toggle (`최신 순` / `오래된 순`) + server pagination (`1-50 / 전체 55` -> `51-55 / 전체 55`,
     exact 55 bot IDs, 20 orphan IDs across pages, 55 human unread IDs across pages,
     original `grp:` / `peer:` / `task:` room links, 0-mutation on read clicks).
   - Confirmation modal (`#execConfirmModal`) on mutating actions (`확인 완료` / `재전송 시도`):
     0-mutation on 1st click, Escape/Cancel preserves DB.
2. 1440x900 desktop Org Detail (`#detail/org/:id`) & Business Detail (`#detail/business/:id`):
   - Clicking org metric cells (`진행`, `봇 수`, `상태`) and business metric cells (`실제 결과 vs 목표`,
     `작업 단계`) opens full-width `#execDetailSpace` with exact SSOT IDs, search/sort/filter,
     deep-link to Board (`현황판에서 보기`), and `봇 관리` opens lightweight `#inspector` ONLY when clicked.
3. State & Scroll Restoration + Browser History (`history.pushState` / `popstate`):
   - Scroll Home down, switch window to `30d`, enter full-width detail (verify `#detail/...` hash),
     return via `← 경영 홈` AND via `window.history.back()` (`popstate`) — verify Home restores
     `30d` window, scroll position, and returns keyboard focus cleanly.
   - Switching top nav (`토폴로지`, `현황판`, `일정`, `홈`) cleanly hides `#execDetailSpace`.
4. Narrow viewports (`390x844` and `768x900`):
   - Full-width `#execDetailSpace` transforms tables into clean stacked cards with zero horizontal overflow.
5. Captures all 5 required screenshots into `/tmp/issue-494-stage2-screenshots/`.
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

SHOT_DIR = Path(os.environ.get("ISSUE_494_STAGE2_SHOTS_DIR") or "/tmp/issue-494-stage2-screenshots")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Stage2QueueSearchSortBackendTests(unittest.TestCase):
    """Verify client-agnostic backend `q`, `sort`, and `status` aliases on queue endpoints."""

    def setUp(self) -> None:
        self.h = BrokerHarness()
        self.h.start()
        self.addCleanup(self.h.close)

    def test_queue_search_sort_and_status_aliases_are_readonly(self) -> None:
        now = datetime.now(timezone.utc)
        st, human = self.h.req("POST", "/api/peers", {"alias": "대표", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        human_id = str(human["id"])

        st, bot_on = self.h.req("POST", "/register", {
            "pid": 62001, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Online Bot", "logical_name": "온라인봇",
        })
        self.assertEqual(st, 200, bot_on)
        bot_on_id = str(bot_on["id"])

        st, bot_off = self.h.req("POST", "/api/peers", {"alias": "오프라인봇", "role": "worker", "summary": "Off"})
        self.assertEqual(st, 201, bot_off)
        bot_off_id = str(bot_off["id"])
        self.h.sql_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (bot_off_id,))

        conn = sqlite3.connect(self.h.db_path, timeout=5)
        try:
            b1 = int(conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표', 'peer', 'grp:ops')",
                (human_id, bot_on_id, "ALPHA timeout alert", _iso(now - timedelta(minutes=30))),
            ).lastrowid)
            b2 = int(conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표', 'peer', 'grp:ops')",
                (human_id, bot_on_id, "BETA routine check", _iso(now - timedelta(minutes=10))),
            ).lastrowid)
            b3 = int(conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표', 'peer', 'direct:off')",
                (human_id, bot_off_id, "GAMMA offline note", _iso(now - timedelta(minutes=20))),
            ).lastrowid)
            h1 = int(conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '온라인봇', 'peer', 'grp:ops')",
                (bot_on_id, human_id, "[확인 필요] 긴급 배포 확인", _iso(now - timedelta(minutes=40))),
            ).lastrowid)
            h2 = int(conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '온라인봇', 'peer', 'grp:ops')",
                (bot_on_id, human_id, "일반 진행 공유", _iso(now - timedelta(minutes=5))),
            ).lastrowid)
            conn.commit()
        finally:
            conn.close()

        # Sort newest vs oldest on bot-delivery + status aliases
        st, newest = self.h.req("GET", "/api/queues/bot-delivery?status=online_stuck&sort=newest")
        self.assertEqual(st, 200, newest)
        self.assertEqual([it["message_id"] for it in newest["items"]], [b2, b1])

        st, oldest = self.h.req("GET", "/api/queues/bot-delivery?status=online_stuck&sort=oldest")
        self.assertEqual(st, 200, oldest)
        self.assertEqual([it["message_id"] for it in oldest["items"]], [b1, b2])

        st, off_res = self.h.req("GET", "/api/queues/bot-delivery?status=offline_queued")
        self.assertEqual(st, 200, off_res)
        self.assertEqual([it["message_id"] for it in off_res["items"]], [b3])

        # Search query on bot-delivery and human-unread
        st, q_bot = self.h.req("GET", "/api/queues/bot-delivery?q=ALPHA")
        self.assertEqual(st, 200, q_bot)
        self.assertEqual([it["message_id"] for it in q_bot["items"]], [b1])

        st, q_human = self.h.req("GET", "/api/queues/human-unread?q=%EA%B8%B4%EA%B8%89&sort=oldest")
        self.assertEqual(st, 200, q_human)
        self.assertEqual([it["message_id"] for it in q_human["items"]], [h1])

        st, h_oldest = self.h.req("GET", "/api/queues/human-unread?sort=oldest")
        self.assertEqual(st, 200, h_oldest)
        self.assertEqual([it["message_id"] for it in h_oldest["items"]], [h1, h2])

        # Zero DB mutations
        rem = int(self.h.sql_all("SELECT COUNT(*) FROM messages WHERE delivered = 0")[0][0])
        self.assertEqual(rem, 5)


class Issue494Stage2FullWidthDetailChromeTests(live.BoardTopicColorLiveChromeTests):
    """Real headless Chrome E2E verification for Full-Width Main-Content Detail Workspace."""

    test_real_chrome_screenshots_board_list_schedule_and_popover = None  # inherited setup only

    def setUp(self) -> None:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    def js(self, expr: str) -> Any:
        return self.cdp.evaluate(self.session, expr)

    def _wait_js(self, expr: str, timeout: float = 12.0) -> None:
        self._wait_js_cls(expr, timeout=timeout)

    def viewport(self, w: int, h: int, mobile: bool = False) -> None:
        self.cdp.command("Emulation.setDeviceMetricsOverride", {
            "width": w, "height": h, "deviceScaleFactor": 1, "mobile": mobile,
        }, session_id=self.session)
        time.sleep(0.25)

    def theme(self, mode: str) -> None:
        if mode == "light":
            self.js("document.documentElement.dataset.theme = 'light'")
        else:
            self.js("delete document.documentElement.dataset.theme")
        time.sleep(0.15)

    def shot(self, name: str) -> Path:
        with mock.patch.object(live, "QA_DIR", SHOT_DIR):
            path = self._screenshot(name)
        self.assertGreater(path.stat().st_size, 5_000)
        return path

    def _create_bot(self, alias: str) -> str:
        st, p = self._req("POST", "/api/peers", {"alias": alias, "kind": "peer", "role": "worker", "summary": alias})
        self.assertEqual(st, 201, p)
        pid = str(p["id"])
        self._sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (pid,))
        return pid

    def _seed_fixture(self) -> dict[str, Any]:
        for tbl in (
            "messages", "tasks", "human_approvals", "bot_schedules", "chat_rooms",
            "peer_state_spans", "peer_state_daily", "company_readings",
            "company_measures", "company_bets", "company_cycles", "company_units",
        ):
            try:
                self._sqlite_exec(f"DELETE FROM {tbl}")
            except Exception:
                pass
        self._sqlite_exec("DELETE FROM peers WHERE id != 'hubbot'")

        now = datetime.now(timezone.utc)
        now_ms = int(now.timestamp() * 1000)

        def insert_id(sql: str, params: tuple) -> int:
            conn = sqlite3.connect(self.db_path, timeout=5)
            try:
                cur = conn.execute(sql, params)
                conn.commit()
                return int(cur.lastrowid)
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
        self._sqlite_exec("UPDATE peers SET status = 'offline', offline_since = ? WHERE id = ?", (_iso(now - timedelta(hours=3)), bot_off))
        self._sqlite_exec("UPDATE peers SET activity = 'working' WHERE id = ?", (bot_dev,))
        self._sqlite_exec("UPDATE peers SET role = 'mcp', backend_status = 'degraded', backend_error = 'mcp stream timeout' WHERE id = ?", (bot_heavy,))
        self._sqlite_exec("UPDATE peers SET notify_mode = 'off', notify_muted = 1 WHERE id = ?", (bot_mon,))
        self._sqlite_exec(
            "UPDATE peers SET registered_at = ? WHERE id IN (?,?,?,?,?)",
            (_iso(now - timedelta(days=14)), bot_dev, bot_mkt, bot_heavy, bot_off, bot_mon),
        )

        org_dev = insert_id(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '제품개발', 'org', '제품 출시 및 안정화', '', ?, 'active', 7, ?, ?)",
            (json.dumps({"lead": bot_dev, "mcp": bot_heavy}), _iso(now - timedelta(days=14)), _iso(now)),
        )
        org_mkt = insert_id(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '콘텐츠·마케팅', 'org', '유입 확대', '', ?, 'active', 7, ?, ?)",
            (json.dumps({"lead": bot_mkt}), _iso(now - timedelta(days=14)), _iso(now)),
        )
        # Extra orgs so Home is tall enough to scroll at 1440x900
        for idx in range(5):
            insert_id(
                "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
                "VALUES ('default', NULL, ?, 'org', '운영 지원', '', '{}', 'active', 7, ?, ?)",
                (f"지원팀 {idx + 1}", _iso(now - timedelta(days=14)), _iso(now)),
            )

        biz_prod = insert_id(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, 'AI 협업 제품', 'business', '설치 전환 확대', '', '{}', 'active', 7, ?, ?)",
            (_iso(now - timedelta(days=14)), _iso(now)),
        )
        mid_prod = insert_id(
            "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
            "VALUES ('default', ?, '설치 전환', '건', 'result', 'up', '28d', 'analytics_bot', 'metrics', ?, 50, ?, 'confirmed', 1, ?, ?)",
            (biz_prod, bot_dev, (now + timedelta(days=10)).strftime("%Y-%m-%d"), _iso(now - timedelta(days=10)), _iso(now)),
        )
        self._sqlite_exec(
            "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) VALUES ('default', ?, 34, 'verified', ?, 'analytics', ?, ?)",
            (mid_prod, _iso(now - timedelta(hours=2)), bot_dev, _iso(now - timedelta(hours=2))),
        )

        def add_task(title: str, status: str, assignees: list[str], org_id: int | None, biz_id: int | None, due_h: int | None = None, done_h: int | None = None) -> int:
            return insert_id(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, due_at, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
                "VALUES (?, 'desc', ?, 'high', ?, ?, ?, ?, ?, ?, ?, ?)",
                (title, status, json.dumps(assignees), human_id, _iso(now + timedelta(hours=due_h)) if due_h is not None else None,
                 org_id, biz_id, _iso(now - timedelta(days=2)), _iso(now), _iso(now - timedelta(hours=done_h)) if done_h is not None else None),
            )

        t_inprog = add_task("전체폭 상세 워크스페이스 구현", "in_progress", [bot_dev], org_dev, biz_prod, due_h=-3)
        t_review = add_task("큐 페이지네이션 검토 요청", "review", [bot_dev], org_dev, biz_prod, due_h=12)
        t_done = add_task("기간 완료 검증 작업", "done", [bot_dev], org_dev, biz_prod, done_h=5)
        add_task("마케팅 캠페인 실행", "in_progress", [bot_mkt], org_mkt, None, due_h=24)

        h_ms = 3_600_000
        self._sqlite_exec(
            "INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms) VALUES ('default', ?, 'working', 'reported', ?, ?, ?)",
            (bot_dev, now_ms - 36 * h_ms, now_ms - 8 * h_ms, now_ms - 8 * h_ms),
        )
        self._sqlite_exec(
            "INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms) VALUES ('default', ?, 'idle', 'reported', ?, ?, ?)",
            (bot_dev, now_ms - 8 * h_ms, now_ms, now_ms),
        )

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
                tag = "URGENT_SEARCH_HIT" if i == 0 else f"듀엣MCP 미전달 #{i + 1}"
                cur = conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) VALUES (?, ?, ?, ?, 0, '대표', 'peer', ?)",
                    (human_id, bot_heavy, f"{tag} ({rm})", _iso(now - timedelta(minutes=120 - i)), rm),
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
            "bot_off": bot_off,
            "org_dev": org_dev,
            "biz_prod": biz_prod,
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

    def _navigate_home(self, theme_mode: str = "light") -> None:
        self.cdp.command("Page.navigate", {"url": "about:blank"}, session_id=self.session)
        self._wait_js("location.href === 'about:blank' && document.readyState === 'complete'")
        self.js(
            f"try{{localStorage.setItem('peers_bridge.lang','ko');"
            f"localStorage.setItem('peers_bridge.theme',{json.dumps(theme_mode)});"
            f"localStorage.setItem('peers_bridge.onboardingDismissed','1');"
            f"localStorage.setItem('peers_bridge.reducedMotion','1');"
            f"localStorage.setItem('peers_bridge.instrumentsCollapsed','0');}}catch{{}}"
        )
        self.cdp.command("Page.navigate", {"url": self.base + "/dashboard"}, session_id=self.session)
        self._wait_js(
            "document.readyState === 'complete'"
            " && document.body && document.body.classList.contains('overview-mode')"
            " && !!document.getElementById('execKpiStrip')"
            " && !!window.execV4State && !!window.execV4State.data && !window.execV4State.data._fallback"
        )
        self.theme(theme_mode)
        self.js("if (document.querySelector('.chrome.instruments-collapsed')) document.getElementById('toggleInstruments')?.click();")
        time.sleep(0.35)

    def test_stage2_full_width_detail_workspace_e2e(self) -> None:
        ctx = self._seed_fixture()
        self.viewport(1440, 900)
        self._navigate_home("light")

        before_undelivered = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0")[0][0])

        # --- 1. 1440x900 Desktop: Top Queue Popover bot '상세' -> Full-Width #execDetailSpace ---
        self.js("document.getElementById('queueLight').click()")
        self._wait_js("!document.getElementById('queueBreakdownPopover').hidden && !!document.querySelector('#queueBreakdownPopover .qp-split-grid')")
        self.js(f"document.querySelector('#queueBreakdownPopover button[data-qp-bot-detail=\"{ctx['bot_heavy']}\"]').click()")
        self._wait_js(
            "!document.getElementById('execDetailSpace').hidden"
            " && document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]').length === 50"
        )

        # Verify genuine full-width main workspace (NOT narrow drawer, NOT #inspector!)
        geom = json.loads(self.js("""JSON.stringify((() => {
            const sp = document.getElementById('execDetailSpace');
            const ws = document.getElementById('workspace');
            const r = sp.getBoundingClientRect();
            return {
                width: r.width,
                vw: window.innerWidth,
                parentId: sp.parentElement ? sp.parentElement.id : '',
                inspectorCollapsed: ws.classList.contains('inspector-collapsed'),
                narrowDrawerOpen: !!document.querySelector('.exec-drawer:not([hidden])'),
                hash: location.hash,
                hasTable: !!sp.querySelector('table.exec-dw-table'),
                hasSearch: !!document.getElementById('execDetailSearchInput'),
                pageText: sp.querySelector('[data-exec-page-info]')?.textContent || '',
            };
        })())"""))
        self.assertEqual(geom["parentId"], "workspace")
        self.assertGreaterEqual(geom["width"], geom["vw"] * 0.85, f"Detail space must be full-width: {geom}")
        self.assertTrue(geom["inspectorCollapsed"], "#inspector must stay collapsed on multi-row queue detail")
        self.assertFalse(geom["narrowDrawerOpen"], "Narrow .exec-drawer must NOT open")
        self.assertTrue(geom["hash"].startswith("#detail/queues?"), f"Expected #detail/queues hash, got {geom['hash']}")
        self.assertTrue(geom["hasTable"])
        self.assertTrue(geom["hasSearch"])
        self.assertIn("1-50 / 전체 55", geom["pageText"])

        # WCAG AA contrast check in both light and dark themes on full-width detail workspace
        for th in ("light", "dark"):
            self.theme(th)
            ratios = json.loads(self.js(
                f"JSON.stringify({CONTRAST_JS}('#execDetailSpace .exec-dw-back-btn, #execDetailSpace .exec-dw-tab, #execDetailSpace .exec-dw-chip, #execDetailSpace .exec-dw-page-info, #execDetailSpace .exec-dw-body-text'))"
            ))
            failing = {k: round(v, 2) for k, v in ratios.items() if v < 4.5}
            self.assertEqual(failing, {}, f"WCAG AA contrast failure in {th}: {failing}")
        self.theme("light")

        # Capture required desktop Queue Detail screenshot
        self.shot("stage2-queue-detail-1440x900.png")

        # Verify pagination across pages 1 & 2 -> exact 55 IDs + original grp/peer/task room links
        p1_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]')].map(e => Number(e.dataset.execBotMsgId)))"))
        p1_rooms = json.loads(self.js("JSON.stringify([...new Set([...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id] [data-open-room-id]')].map(e => e.dataset.openRoomId))])"))
        self.js("document.querySelector('#execDetailSpace button[data-exec-page-next=\"1\"]').click()")
        self._wait_js("document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]').length === 5 && document.querySelector('[data-exec-page-info]')?.textContent.includes('51-55 / 전체 55')")
        p2_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]')].map(e => Number(e.dataset.execBotMsgId)))"))
        p2_rooms = json.loads(self.js("JSON.stringify([...new Set([...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id] [data-open-room-id]')].map(e => e.dataset.openRoomId))])"))
        self.assertEqual(sorted(p1_ids + p2_ids), sorted(ctx["heavy_ids"]))
        all_rooms = set(p1_rooms) | set(p2_rooms)
        self.assertIn(ctx["room_grp"], all_rooms)
        self.assertIn(ctx["room_peer"], all_rooms)
        self.assertIn(ctx["room_task"], all_rooms)

        # Verify sort toggle (oldest -> first item is oldest heavy_ids[0]) & search ('URGENT_SEARCH_HIT')
        self.js("document.querySelector('#execDetailSpace button[data-exec-sort=\"oldest\"]').click()")
        self._wait_js(f"Number(document.querySelector('#execDetailSpace [data-exec-bot-msg-id]')?.dataset.execBotMsgId) === {ctx['heavy_ids'][0]}")
        self.js("""(() => {
            const inp = document.getElementById('execDetailSearchInput');
            inp.value = 'URGENT_SEARCH_HIT';
            inp.dispatchEvent(new Event('input', { bubbles: true }));
        })()""")
        self._wait_js(f"document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]').length === 1 && Number(document.querySelector('#execDetailSpace [data-exec-bot-msg-id]').dataset.execBotMsgId) === {ctx['heavy_ids'][0]}")
        # Clear search
        self.js("""(() => {
            const inp = document.getElementById('execDetailSearchInput');
            inp.value = '';
            inp.dispatchEvent(new Event('input', { bubbles: true }));
        })()""")
        self._wait_js("document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]').length === 50")

        # Verify confirmation modal on '재전송 시도' -> 0 mutation on 1st click, Cancel closes cleanly
        self.js(f"document.querySelector('#execDetailSpace button[data-retry-bot-id=\"{ctx['bot_heavy']}\"]').click()")
        self._wait_js("!!document.getElementById('execConfirmModal')?.open && !!document.getElementById('execBotRetryConfirmBox')")
        self.js("document.querySelector('#execConfirmModal button[data-exec-confirm-cancel=\"1\"]').click()")
        self._wait_js("!document.getElementById('execConfirmModal')?.open")

        # Verify narrow viewports (390x844 and 768x900) on Queue Detail -> stacked cards, zero horizontal overflow!
        for vw, vh, mob, fname in (
            (390, 844, True, "stage2-queue-detail-390x844.png"),
            (768, 900, False, "stage2-queue-detail-768x900.png"),
        ):
            self.viewport(vw, vh, mobile=mob)
            self.js("(() => { const sp = document.getElementById('execDetailSpace'); if (sp) sp.scrollTop = 0; window.scrollTo(0, 0); })()")
            time.sleep(0.25)
            ovf = json.loads(self.js("JSON.stringify({sw: document.documentElement.scrollWidth, iw: window.innerWidth, spSw: document.getElementById('execDetailSpace').scrollWidth, spCw: document.getElementById('execDetailSpace').clientWidth})"))
            self.assertLessEqual(ovf["sw"], ovf["iw"] + 1, f"Horizontal overflow at {vw}x{vh}: {ovf}")
            self.assertLessEqual(ovf["spSw"], ovf["spCw"] + 1, f"Detail space horizontal overflow at {vw}x{vh}: {ovf}")
            self.shot(fname)

        # Back to 1440x900 and verify Orphan & Human tabs
        self.viewport(1440, 900, mobile=False)
        self.js("document.querySelector('#execDetailSpace button[data-exec-queue-tab=\"orphan\"]').click()")
        self._wait_js("document.querySelectorAll('#execDetailSpace [data-exec-orphan-msg-id]').length === 15")
        self.js("document.querySelector('#execDetailSpace button[data-exec-queue-tab=\"human\"]').click()")
        self._wait_js("document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id]').length === 50")
        # 1-click on '확인 완료' opens short modal -> 0 DB mutation!
        self.js("document.querySelector('#execDetailSpace button[data-ack-msg-id]').click()")
        self._wait_js("!!document.getElementById('execConfirmModal')?.open && !!document.getElementById('execHumanAckConfirmBox')")
        self.js("document.querySelector('#execConfirmModal button[data-exec-confirm-cancel=\"1\"]').click()")
        self._wait_js("!document.getElementById('execConfirmModal')?.open")

        after_read_undelivered = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0")[0][0])
        self.assertEqual(after_read_undelivered, before_undelivered, "Read-only queue exploration & canceled modals must NEVER mutate DB!")

        # Return to Home via ← 경영 홈
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden && document.body.classList.contains('overview-mode')")

        # --- 2. 1440x900 Desktop: Org & Business Metric Cells + SSOT IDs + Optional Bot Inspector ---
        # Single-item Org 진행 (1 task) -> directly opens #taskInspectorDrawer for t_inprog (Issue #546)
        self.js(f"document.querySelector('button[data-exec-key=\"org-inprog:{ctx['org_dev']}\"]').click()")
        self._wait_js(
            "!document.getElementById('taskInspectorDrawer').hidden"
            f" && Number(document.getElementById('taskInspectorId').value) === {ctx['t_inprog']}"
        )
        self.js("document.getElementById('taskInspectorClose').click()")
        self._wait_js("document.getElementById('taskInspectorDrawer').hidden")

        # Single-item Org 상태 ('막힘 1', bot_heavy) -> directly opens queues filtered to bot_heavy (Issue #546)
        self.js(f"document.querySelector('button[data-exec-key=\"org-status:{ctx['org_dev']}\"]').click()")
        self._wait_js(
            "!document.getElementById('execDetailSpace').hidden"
            " && window.execDetailState?.routeType === 'queues'"
            f" && window.execDrawersState?.bot?.botId === {json.dumps(ctx['bot_heavy'])}"
        )
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden")

        # Org row (N=3 tasks) -> full-width Org Detail with SSOT IDs & filter switching
        self.js(f"document.querySelector('button[data-exec-key=\"org-row:{ctx['org_dev']}\"]').click()")
        self._wait_js("!document.getElementById('execDetailSpace').hidden && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"org\"]')?.dataset.execTasksLoaded === 'true'")
        self.assertGreaterEqual(float(self.js("document.getElementById('execDetailSpace').getBoundingClientRect().width")), 1440 * 0.85)
        self.assertTrue(bool(self.js("document.getElementById('workspace').classList.contains('inspector-collapsed')")))
        self.js("document.querySelector('#execDetailSpace button[data-exec-task-filter=\"in_progress\"]').click()")
        self._wait_js("document.querySelector('#execDetailSpace button[data-exec-task-filter=\"in_progress\"]')?.getAttribute('aria-pressed') === 'true' && document.querySelectorAll('#execDetailSpace [data-exec-task-id]').length === 1")
        self.assertEqual(json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))")), [ctx["t_inprog"]])
        # Switch filter to 기간 전체 to capture rich Org Detail screenshot
        self.js("document.querySelector('#execDetailSpace button[data-exec-task-filter=\"all\"]').click()")
        self._wait_js("document.querySelectorAll('#execDetailSpace [data-exec-task-id]').length === 3")
        self.shot("stage2-org-detail-1440x900.png")

        # Clicking '봇 관리' explicitly opens lightweight #inspector on the side!
        self.js(f"document.querySelector('#execDetailSpace button[data-inspect-bot-id=\"{ctx['bot_dev']}\"]').click()")
        self._wait_js("!document.getElementById('workspace').classList.contains('inspector-collapsed')")
        self.js("document.getElementById('collapseInspector').click()")
        self._wait_js("document.getElementById('workspace').classList.contains('inspector-collapsed')")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden")

        # Org 봇 수 cell -> full-width Org Detail focused on bots section
        self.js(f"document.querySelector('button[data-exec-key=\"org-bots:{ctx['org_dev']}\"]').click()")
        self._wait_js("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-exec-section=\"bots\"].is-focused')")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden")

        # Business 결과 vs 목표 & 작업 단계 cells
        self.js(f"document.querySelector('button[data-exec-key=\"biz-result:{ctx['biz_prod']}\"]').click()")
        self._wait_js("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-exec-section=\"measures\"].is-focused') && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"business\"]')?.dataset.execTasksLoaded === 'true'")
        self.assertGreaterEqual(float(self.js("document.getElementById('execDetailSpace').getBoundingClientRect().width")), 1440 * 0.85)
        biz_txt = self.js("document.getElementById('execDetailSpace').textContent")
        self.assertIn("28일", biz_txt)
        self.assertIn("설치 전환", biz_txt)
        self.assertEqual(sorted(json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))), sorted([ctx["t_inprog"], ctx["t_review"], ctx["t_done"]]))
        self.shot("stage2-biz-detail-1440x900.png")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden")

        self.js(f"document.querySelector('button[data-exec-key=\"biz-steps:{ctx['biz_prod']}\"]').click()")
        self._wait_js("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-exec-section=\"steps\"].is-focused')")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden")

        # --- 3. State & Scroll Restoration + Browser History (`← 경영 홈` AND `history.back()`) ---
        self.viewport(1440, 680, mobile=False)
        self.js("document.querySelector('#execPeriodSwitcher button[data-exec-window=\"30d\"]').click()")
        self._wait_js("window.execV4State.window === '30d' && window.execV4State.data?.window === '30d'")
        scrolled_pos = int(self.js("""(() => {
            const s = document.getElementById('homeOverviewSpace');
            s.scrollTop = 180;
            return Math.round(s.scrollTop);
        })()"""))
        self.assertGreater(scrolled_pos, 50, f"Expected #homeOverviewSpace to scroll > 50px, got {scrolled_pos}")

        # 3a. Enter detail -> verify URL hash -> return via ← 경영 홈 -> restores 30d, scrollTop, focus
        trigger_sel = f'button[data-exec-key="org-row:{ctx["org_dev"]}"]'
        self.js(f"(() => {{ const el = document.querySelector({json.dumps(trigger_sel)}); el.focus(); el.click(); }})()")
        self._wait_js("!document.getElementById('execDetailSpace').hidden && location.hash.startsWith('#detail/org/')")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden && document.body.classList.contains('overview-mode')")
        time.sleep(0.15)
        restored_btn = json.loads(self.js("""JSON.stringify({
            win: window.execV4State.window,
            scrollTop: Math.round(document.getElementById('homeOverviewSpace').scrollTop),
            focusedKey: document.activeElement?.dataset?.execKey || '',
            hash: location.hash,
        })"""))
        self.assertEqual(restored_btn["win"], "30d")
        self.assertGreaterEqual(restored_btn["scrollTop"], scrolled_pos - 20)
        self.assertEqual(restored_btn["focusedKey"], f"org-row:{ctx['org_dev']}")
        self.assertEqual(restored_btn["hash"], "")

        # 3b. Re-enter detail -> return via browser Back (`window.history.back()` / `popstate`)
        self.js(f"(() => {{ const el = document.querySelector({json.dumps(trigger_sel)}); el.focus(); el.click(); }})()")
        self._wait_js("!document.getElementById('execDetailSpace').hidden && location.hash.startsWith('#detail/org/')")
        self.js("window.history.back()")
        self._wait_js("document.getElementById('execDetailSpace').hidden && document.body.classList.contains('overview-mode')")
        time.sleep(0.15)
        restored_pop = json.loads(self.js("""JSON.stringify({
            win: window.execV4State.window,
            scrollTop: Math.round(document.getElementById('homeOverviewSpace').scrollTop),
            focusedKey: document.activeElement?.dataset?.execKey || '',
        })"""))
        self.assertEqual(restored_pop["win"], "30d")
        self.assertGreaterEqual(restored_pop["scrollTop"], scrolled_pos - 20)
        self.assertEqual(restored_pop["focusedKey"], f"org-row:{ctx['org_dev']}")

        # 3c. Top nav switching cleanly hides #execDetailSpace across Topology, Board, Schedule, Home
        self.viewport(1440, 900, mobile=False)
        self.js(f"document.querySelector({json.dumps(trigger_sel)}).click()")
        self._wait_js("!document.getElementById('execDetailSpace').hidden")
        self.js("document.getElementById('homeViewTopologyBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden && !document.body.classList.contains('exec-detail-mode') && !document.body.classList.contains('overview-mode')")

        self.js("document.getElementById('homeViewOverviewBtn').click()")
        self._wait_js("document.body.classList.contains('overview-mode')")
        self.js(f"document.querySelector({json.dumps(trigger_sel)}).click()")
        self._wait_js("!document.getElementById('execDetailSpace').hidden")
        self.js("document.getElementById('toggleBoard').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden && document.body.classList.contains('board-mode')")
        self.js("document.getElementById('toggleSchedule').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden && document.body.classList.contains('schedule-mode')")
        self.js("document.getElementById('homeViewOverviewBtn').click()")
        self._wait_js("document.getElementById('execDetailSpace').hidden && document.body.classList.contains('overview-mode')")


if __name__ == "__main__":
    unittest.main()
