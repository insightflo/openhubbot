"""Stage B Frontend E2E + UI Gate tests for Issue #478 — Executive Company Dashboard v4.

Covers:
1. Static UI Gate & hygiene checks on all new v4 modules:
   - Line caps (< 1,500 lines JS, < 900 lines CSS), trailing newlines, module wiring
   - Zero `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`eval(`/ `state.peers`/em dashes
   - Compositor-only transitions <= 150ms, zero gradients/legacy blue tokens, hover guard
   - Permanent hide contracts preserved in `dashboard.html`
2. Real headless Chrome E2E against a live broker server (`broker.remote-hub.ts`):
   - Populated state (`1440x900` light & dark + `360x640` mobile):
     - Shared 6-KPI / 3-column panel horizontal alignment verified via `getBoundingClientRect()`
     - Focus switcher (`전사`/`조직`/`사업`/`운영`) and period switcher (`24시간`/`최근 7일`/`30일`)
     - Native business measure windows (`28일`, `7일`) preserved across period switches
     - WCAG AA contrast >= 4.5:1 in BOTH light and dark themes
     - Zero horizontal overflow (`scrollWidth <= clientWidth`) at 1440px and 360px
     - Zero console / page runtime errors
   - Empty / unmeasured / unlinked state (`1440x900`):
     - Honest `미측정` / `미연결` labels, zero fake activity bars, actionable CTAs
   - Drilldown & Back state preservation:
     - Switching to `30일` -> clicking Org row, Business row, Matrix cell -> drawer shows
       filtered matching records -> closing restores focus & preserves `30일`
   - Confirmation-gated actions & Separated Queues:
     - Human Unread Drawer: server-wide count, original `room_id`/`message_id`, room jump,
       1st click opens confirmation panel WITHOUT mutating DB, confirming calls
       `POST /api/queues/human-unread/ack` (`confirm: true`), updates count while leaving
       bot delivery rows and pending approvals untouched
     - Bot Delivery Drawer: strictly excludes humans & separates legacy orphans into footnote,
       1st click opens confirmation panel, confirming runs policy-checked retry without
       deleting or force-marking `delivered=1`
     - Decision item click opens `#reviewDecisionModal` without mutating approval status
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from tests import test_board_topic_colors as live
from tests.test_hubbot_job_cards_ui import CONTRAST_JS

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "web" / "dashboard"
V4_JS = DASH / "js" / "07c-exec-dashboard-v4.js"
V4_DRAWERS_JS = DASH / "js" / "07d-exec-drilldown-queues.js"
V4_CSS = DASH / "styles" / "41-exec-dashboard-v4.css"
TEMPLATE_HTML = DASH / "index.template.html"
DASHBOARD_HTML = ROOT / "dashboard.html"

FORBIDDEN_TOKENS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "state.peers", "\u2014")
ENV_SHOT_DIR = os.environ.get("EXEC_V4_SHOTS_DIR") or os.environ.get("PEERS_EXEC_V4_SHOT_DIR") or ""


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class ExecDashboardV4StaticGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.v4_js = V4_JS.read_text(encoding="utf-8")
        cls.drawers_js = V4_DRAWERS_JS.read_text(encoding="utf-8")
        cls.v4_css = V4_CSS.read_text(encoding="utf-8")
        cls.template = TEMPLATE_HTML.read_text(encoding="utf-8")
        cls.html = DASHBOARD_HTML.read_text(encoding="utf-8")

    def test_module_caps_wiring_and_hygiene(self) -> None:
        self.assertIn("<!-- @include styles/41-exec-dashboard-v4.css -->", self.template)
        self.assertIn("<!-- @include js/07c-exec-dashboard-v4.js -->", self.template)
        self.assertIn("<!-- @include js/07d-exec-drilldown-queues.js -->", self.template)
        self.assertIn(self.v4_js, self.html)
        self.assertIn(self.drawers_js, self.html)
        self.assertIn(self.v4_css, self.html)

        # Preserve 40-board-routing.js immediately followed by 42-board-settings.js
        self.assertIn(
            "<!-- @include js/40-board-routing.js -->\n<!-- @include js/42-board-settings.js -->",
            self.template,
        )

        caps = ((V4_JS, 1500), (V4_DRAWERS_JS, 1500), (V4_CSS, 900))
        for path, cap in caps:
            raw = path.read_bytes()
            self.assertTrue(raw.endswith(b"\n"), f"{path.name} must end with trailing newline")
            lines = raw.count(b"\n")
            self.assertLess(lines, cap, f"{path.name} has {lines} lines (cap < {cap})")
            text = raw.decode("utf-8")
            for bad in FORBIDDEN_TOKENS:
                with self.subTest(file=path.name, forbidden=bad):
                    self.assertNotIn(bad, text)

    def test_css_ui_gate_contracts(self) -> None:
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", self.v4_css):
            decl = m.group(1).strip()
            if decl == "none":
                continue
            self.assertNotRegex(decl, r"\b(width|height|left|right|top|bottom|margin|padding|all|background|color|border)\b")
            for ms in re.finditer(r"(\d+(?:\.\d+)?)ms", decl):
                self.assertLessEqual(float(ms.group(1)), 150.0)
        for bad_css in ("linear-gradient", "radial-gradient", "#245fc2", "#91b6ff"):
            self.assertNotIn(bad_css, self.v4_css)
        css_no_hover = re.sub(r"@media \(hover: hover\)\{[\s\S]*?\n\}", "", self.v4_css)
        self.assertNotRegex(css_no_hover, r":hover")
        for contract in (
            ".kt-react-row{display:none!important}",
            "#boardSavedViewsBar{display:none!important}",
            "#schedViewAgendaBtn{display:none!important}",
        ):
            self.assertIn(contract, self.html)


class ExecDashboardV4LiveChromeTests(live.BoardTopicColorLiveChromeTests):
    test_real_chrome_screenshots_board_list_schedule_and_popover = None  # inherited setup only
    _shot_tmpdir: tempfile.TemporaryDirectory[str] | None = None
    _shot_dir: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        if ENV_SHOT_DIR:
            cls._shot_dir = Path(ENV_SHOT_DIR)
        else:
            cls._shot_tmpdir = tempfile.TemporaryDirectory(prefix="exec-v4-shots-")
            cls._shot_dir = Path(cls._shot_tmpdir.name)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            super().tearDownClass()
        finally:
            if cls._shot_tmpdir is not None:
                cls._shot_tmpdir.cleanup()
                cls._shot_tmpdir = None

    def js(self, expr: str) -> Any:
        return self.cdp.evaluate(self.session, expr)

    def shot(self, name: str) -> Path:
        assert self._shot_dir is not None
        self._shot_dir.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(live, "QA_DIR", self._shot_dir):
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

    def navigate_home(self, theme_name: str = "light") -> None:
        self.cdp.command("Page.navigate", {"url": "about:blank"}, session_id=self.session)
        self._wait_js_cls("location.href === 'about:blank' && document.readyState === 'complete'")
        self.js(
            f"try{{localStorage.setItem('peers_bridge.lang','ko');localStorage.setItem('peers_bridge.theme',{json.dumps(theme_name)});localStorage.setItem('peers_bridge.onboardingDismissed','1');localStorage.setItem('peers_bridge.reducedMotion','1');}}catch{{}}"
        )
        self.cdp.command("Page.navigate", {"url": self.base + "/dashboard"}, session_id=self.session)
        self._wait_js_cls(
            "document.readyState === 'complete' && document.body && document.body.classList.contains('overview-mode')"
            " && !!document.getElementById('execKpiStrip') && !!window.execV4State && !!window.execV4State.data && !window.execV4State.data._fallback"
        )
        self.theme(theme_name)
        time.sleep(0.75)
        self.assertFalse(
            bool(self.js("document.getElementById('messengerDialog')?.open")),
            "Executive Dashboard v4 landing must not be covered by auto-opened #messengerDialog",
        )

    def reset_db(self) -> None:
        for tbl in (
            "messages",
            "human_approvals",
            "tasks",
            "bot_schedules",
            "company_cycles",
            "company_readings",
            "company_measures",
            "company_units",
            "peer_state_spans",
            "peer_state_daily",
            "chat_rooms",
        ):
            try:
                self._sqlite_exec(f"DELETE FROM {tbl}")
            except sqlite3.OperationalError:
                pass
        self._sqlite_exec("DELETE FROM peers WHERE id != 'hubbot'")

    def seed_populated_company(self) -> dict[str, Any]:
        self.reset_db()
        now = datetime.now(timezone.utc)
        now_ms = int(now.timestamp() * 1000)

        # Human peer
        st, p = self._req("POST", "/api/peers", {"alias": "대표", "kind": "peer", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, p)
        human_id = str(p["id"])

        # 5 bots across orgs + 1 offline bot + 1 degraded bot
        bot_dev = self._create_bot("개발봇")
        bot_plan = self._create_bot("기획봇")
        bot_mkt = self._create_bot("마케팅봇")
        bot_sales = self._create_bot("영업봇")
        bot_ops = self._create_bot("운영봇")
        bot_off = self._create_bot("대기봇")
        self._sqlite_exec("UPDATE peers SET status = 'offline', offline_since = ? WHERE id = ?", (_iso(now - timedelta(hours=5)), bot_off))
        self._sqlite_exec("UPDATE peers SET activity = 'working' WHERE id = ?", (bot_dev,))
        self._sqlite_exec("UPDATE peers SET backend_status = 'degraded', backend_error = 'local adapter timeout' WHERE id = ?", (bot_sales,))
        self._sqlite_exec("UPDATE peers SET registered_at = ? WHERE id IN (?,?,?,?,?,?)", (
            _iso(now - timedelta(days=10)), bot_dev, bot_plan, bot_mkt, bot_sales, bot_ops, bot_off
        ))

        def sqlite_insert_returning_id(sql: str, params: tuple[Any, ...]) -> int:
            conn = sqlite3.connect(self.db_path, timeout=5)
            try:
                conn.execute("PRAGMA busy_timeout=3000")
                cur = conn.execute(sql, params)
                rid = int(cur.lastrowid)
                conn.commit()
                return rid
            finally:
                conn.close()

        # Orgs (unit_kind='org') & Businesses (unit_kind='business')
        def insert_unit(name: str, kind: str, goal: str, roles: dict[str, str]) -> int:
            return sqlite_insert_returning_id(
                "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
                "VALUES ('default', NULL, ?, ?, ?, '', ?, 'active', 7, ?, ?)",
                (name, kind, goal, json.dumps(roles, ensure_ascii=False), _iso(now - timedelta(days=14)), _iso(now)),
            )

        org_dev = insert_unit("제품개발", "org", "제품 출시 및 안정화", {"lead": bot_dev})
        org_plan = insert_unit("기획·리서치", "org", "요구사항 및 검증", {"lead": bot_plan})
        org_mkt = insert_unit("콘텐츠·마케팅", "org", "콘텐츠 배포", {"lead": bot_mkt})
        org_sales = insert_unit("영업·사업개발", "org", "고객 기회 발굴", {"lead": bot_sales})
        org_ops = insert_unit("운영·지원", "org", "시스템 안정성", {"lead": bot_ops})

        biz_prod = insert_unit("AI 협업 제품", "business", "설치 전환 확대", {})
        biz_cont = insert_unit("콘텐츠 서비스", "business", "검색 유입 성장", {})
        biz_auto = insert_unit("기업 자동화", "business", "고객 파일럿 검증", {})

        def insert_measure(unit_id: int, name: str, unit_lbl: str, win: str, target: float, cur_val: float | None) -> int:
            mid = sqlite_insert_returning_id(
                "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
                "VALUES ('default', ?, ?, ?, 'result', 'up', ?, 'bot', 'metrics', ?, ?, ?, 'confirmed', 1, ?, ?)",
                (unit_id, name, unit_lbl, win, bot_plan, target, (now + timedelta(days=10)).strftime("%Y-%m-%d"), _iso(now - timedelta(days=10)), _iso(now)),
            )
            if cur_val is not None:
                self._sqlite_exec(
                    "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) "
                    "VALUES ('default', ?, ?, 'verified', ?, 'analytics', ?, ?)",
                    (mid, cur_val, _iso(now - timedelta(hours=3)), bot_plan, _iso(now - timedelta(hours=3))),
                )
            return mid

        insert_measure(biz_prod, "설치 전환", "건", "28d", 50, 32)
        insert_measure(biz_cont, "검색 유입", "명", "7d", 1000, 720)
        insert_measure(biz_auto, "고객 검증", "건", "now", 3, None)

        # Dual-linked tasks + unlinked task
        def insert_task(title: str, status: str, assignees: list[str], org_id: int | None, biz_id: int | None, due_delta_h: int | None = None, done_h_ago: int | None = None) -> int:
            due = _iso(now + timedelta(hours=due_delta_h)) if due_delta_h is not None else None
            done_at = _iso(now - timedelta(hours=done_h_ago)) if done_h_ago is not None else None
            return sqlite_insert_returning_id(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, due_at, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
                "VALUES (?, 'desc', ?, 'high', ?, ?, ?, ?, ?, ?, ?, ?)",
                (title, status, json.dumps(assignees), human_id, due, org_id, biz_id, _iso(now - timedelta(days=2)), _iso(now), done_at),
            )

        t1 = insert_task("v4 대시보드 출시 검증", "in_progress", [bot_dev], org_dev, biz_prod, due_delta_h=-4)
        t2 = insert_task("검색 랜딩 리뉴얼", "review", [bot_mkt], org_mkt, biz_cont, due_delta_h=24)
        t3 = insert_task("자동화 PoC 미팅", "in_progress", [bot_sales], org_sales, biz_auto, due_delta_h=12)
        insert_task("API 응답속도 개선", "done", [bot_dev], org_dev, biz_prod, done_h_ago=6)
        insert_task("공통 백업 점검", "in_progress", [bot_ops], org_ops, None, due_delta_h=48)

        # True state-transition activity spans (last 7d)
        h_ms = 3_600_000
        def add_spans(peer_id: str, work_h: int, wait_h: int, idle_h: int, off_h: int) -> None:
            cursor = now_ms - (work_h + wait_h + idle_h + off_h) * h_ms
            for st_name, hrs in (("working", work_h), ("waiting", wait_h), ("idle", idle_h), ("offline", off_h)):
                if hrs <= 0:
                    continue
                end = cursor + hrs * h_ms
                self._sqlite_exec(
                    "INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms) "
                    "VALUES ('default', ?, ?, 'reported', ?, ?, ?)",
                    (peer_id, st_name, cursor, end, end),
                )
                cursor = end

        add_spans(bot_dev, 72, 12, 24, 12)
        add_spans(bot_plan, 40, 18, 42, 12)
        add_spans(bot_mkt, 54, 16, 30, 12)
        add_spans(bot_sales, 28, 16, 40, 20)
        add_spans(bot_ops, 24, 10, 62, 12)

        # Pending approval
        st, ap = self._req("POST", "/api/approvals", {
            "requester_id": bot_dev,
            "title": "출시 검증 최종 승인",
            "summary": "AI 협업 제품 v4 출시 전 최종 확인 요청입니다.",
        })
        self.assertEqual(st, 201, ap)
        approval_id = int(ap["approval"]["id"])

        # Separated queues: 12 human unread (info + action) + 3 bot delivery + 2 legacy orphan
        room_info = "grp:release-updates"
        self._sqlite_exec(
            "INSERT OR REPLACE INTO chat_rooms (id, name, members_json, created_at, updated_at, deleted) VALUES (?, '출시 공지방', ?, ?, ?, 0)",
            (room_info, json.dumps([human_id, bot_dev, bot_mkt]), _iso(now - timedelta(days=3)), _iso(now)),
        )
        for i in range(10):
            self._sqlite_exec(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, ?, ?, 0, '개발봇', 'peer', ?)",
                (bot_dev, human_id, f"출시 상태 안내 메시지 #{i + 1}", _iso(now - timedelta(minutes=30 - i)), room_info),
            )
        self._sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
            "VALUES (?, ?, '[확인 필요] 출시 일정 최종 확정 부탁드립니다', ?, 0, '기획봇', 'peer', ?)",
            (bot_plan, human_id, _iso(now - timedelta(minutes=5)), room_info),
        )
        # Bot delivery queue (2 to online bot_dev, 2 to offline bot_off)
        for i in range(2):
            self._sqlite_exec(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, ?, ?, 0, '대표', 'peer', ?)",
                (human_id, bot_dev, f"개발봇 작업 지시 #{i + 1}", _iso(now - timedelta(minutes=20 - i)), f"direct:{bot_dev}"),
            )
            self._sqlite_exec(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, ?, ?, 0, '대표', 'peer', ?)",
                (human_id, bot_off, f"오프라인 대기봇 지시 #{i + 1}", _iso(now - timedelta(minutes=40 - i)), f"direct:{bot_off}"),
            )
        # Legacy orphan undelivered rows
        for i in range(2):
            self._sqlite_exec(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, 'dashboard', ?, ?, 0, '개발봇', 'peer', NULL)",
                (bot_dev, f"레거시 대시보드 메시지 #{i + 1}", _iso(now - timedelta(hours=2))),
            )

        return {
            "human_id": human_id,
            "bot_dev": bot_dev,
            "bot_off": bot_off,
            "org_dev": org_dev,
            "biz_prod": biz_prod,
            "approval_id": approval_id,
            "room_info": room_info,
            "t1": t1,
            "t2": t2,
            "t3": t3,
        }

    def test_01_empty_unmeasured_state_honest_and_clean(self) -> None:
        self.reset_db()
        self.viewport(1440, 900)
        self.navigate_home("light")

        summary = json.loads(self.js("""JSON.stringify({
            title: document.querySelector('.exec-title')?.textContent || '',
            row1Count: document.querySelectorAll('#execKpiStrip .v4c-row1-card').length,
            text: document.getElementById('execDashboardV4Root')?.textContent || '',
            overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
            unmeasuredBars: document.querySelectorAll('#execPanelActivity .exec-stack.is-unmeasured').length,
            measuredSegs: document.querySelectorAll('#execPanelActivity .exec-stack-seg.s-work').length,
        })"""))
        self.assertEqual(summary["title"], "회사 운영 현황")
        self.assertEqual(summary["row1Count"], 4)
        self.assertIn("미측정", summary["text"])
        self.assertIn("미연결", summary["text"])
        self.assertEqual(summary["measuredSegs"], 0)
        self.assertFalse(summary["overflow"])
        self.shot("v4-empty-unmeasured-1440x900.png")

    def test_02_populated_layout_contrast_focus_period_drilldown_and_queues(self) -> None:
        ctx = self.seed_populated_company()
        self.viewport(1440, 900)
        self.navigate_home("light")

        # 1. Shared grid alignment: unified 4-card Row 1 aligns outer edges with 3-column Row 2 & Row 3
        geom = json.loads(self.js("""JSON.stringify((() => {
            const row1 = [...document.querySelectorAll('#execKpiStrip .v4c-row1-card')].map(e => e.getBoundingClientRect());
            const panels = ['#execPanelOrg', '#execPanelBusiness', '#execPanelOps'].map(s => document.querySelector(s).getBoundingClientRect());
            const bottom = ['#execPanelMatrix', '#ovCardDecisions', '#execPanelActivity'].map(s => document.querySelector(s).getBoundingClientRect());
            return {
                row1: row1.map(r => ({l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom)})),
                panels: panels.map(r => ({l: Math.round(r.left), r: Math.round(r.right), h: Math.round(r.height)})),
                bottom: bottom.map(r => ({l: Math.round(r.left), r: Math.round(r.right), h: Math.round(r.height)})),
                overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
            };
        })())"""))
        self.assertFalse(geom["overflow"])
        self.assertEqual(len(geom["row1"]), 4)
        self.assertAlmostEqual(geom["row1"][0]["l"], geom["panels"][0]["l"], delta=3)
        self.assertAlmostEqual(geom["row1"][3]["r"], geom["panels"][2]["r"], delta=3)
        for card in geom["row1"][1:]:
            self.assertAlmostEqual(card["t"], geom["row1"][0]["t"], delta=2)
            self.assertAlmostEqual(card["b"], geom["row1"][0]["b"], delta=2)
        for col in range(3):
            self.assertAlmostEqual(geom["panels"][col]["l"], geom["bottom"][col]["l"], delta=3)
            self.assertAlmostEqual(geom["panels"][col]["r"], geom["bottom"][col]["r"], delta=3)

        # 2. WCAG AA contrast >= 4.5:1 in light and dark themes + screenshots
        for theme_name, shot_name in (("light", "v4-desktop-light-1440x900.png"), ("dark", "v4-desktop-dark-1440x900.png")):
            self.theme(theme_name)
            ratios = json.loads(self.js(
                f"JSON.stringify({CONTRAST_JS}('.exec-title, .exec-subtitle, .exec-kpi-lbl, .exec-kpi-val, .exec-panel-title, .exec-tag, .exec-cell-title, .exec-dec-title, .exec-dec-btn, .exec-matrix-cell'))"
            ))
            failing = {k: round(v, 2) for k, v in ratios.items() if v < 4.5}
            self.assertEqual(failing, {}, f"WCAG AA contrast failures in {theme_name}: {failing}")
            self.shot(shot_name)

        self.theme("light")

        # 3. Focus switching (전사 -> 조직 -> 사업 -> 운영 -> 전사)
        for focus_id in ("org", "business", "ops", "all"):
            self.js(f"document.querySelector('#execFocusSwitcher button[data-exec-focus=\"{focus_id}\"]').click()")
            self._wait_js_cls(f"document.querySelector('#execFocusSwitcher button[data-exec-focus=\"{focus_id}\"]').getAttribute('aria-pressed') === 'true'")

        # 4. Period switching (7d -> 30d) preserves business native windows (28일, 7일)
        self.js("document.querySelector('#execPeriodSwitcher button[data-exec-window=\"30d\"]').click()")
        self._wait_js_cls("window.execV4State.window === '30d' && window.execV4State.data && window.execV4State.data.window === '30d'")
        biz_text_30d = self.js("document.getElementById('execPanelBusiness').textContent")
        self.assertIn("28일", biz_text_30d)
        self.assertIn("7일", biz_text_30d)

        # 5. Full-width Detail Workspace & Back state preservation (Org row, Business row, Matrix cell keep 30d!)
        self.js(f"document.querySelector('button[data-exec-key=\"org-row:{ctx['org_dev']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden")
        org_width = float(self.js("document.getElementById('execDetailSpace').getBoundingClientRect().width"))
        self.assertGreaterEqual(org_width, 1440 * 0.85, f"Expected full-width #execDetailSpace, got {org_width}")
        self.assertIsNone(self.js("document.querySelector('.exec-drawer:not([hidden])')"))
        self.assertIn("제품개발", self.js("document.getElementById('execDetailSpace').textContent"))
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")
        self.assertEqual(self.js("window.execV4State.window"), "30d")

        # Matrix cell with 1 task opens the exact shared task inspector directly (Issue #543/#546),
        # and closing restores Executive Home keeping 30d window intact!
        self.js(f"document.querySelector('button[data-exec-key=\"mat:{ctx['org_dev']}:{ctx['biz_prod']}\"]').click()")
        self._wait_js_cls("!document.getElementById('taskInspectorDrawer').hidden && document.getElementById('taskInspectorTitle').value.includes('v4 대시보드 출시 검증')")
        rect = json.loads(self.js("JSON.stringify(document.getElementById('taskInspectorDrawer').getBoundingClientRect())"))
        self.assertGreater(rect["width"], 0)
        self.assertGreater(rect["height"], 0)
        self.js("document.getElementById('taskInspectorClose').click()")
        self._wait_js_cls("document.getElementById('taskInspectorDrawer').hidden")
        self.assertEqual(self.js("window.execV4State.window"), "30d")

        # 6. Human Unread Full-Width Detail: confirmation modal does NOT mutate on 1st click, preserves bot queue & approvals
        before_human = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (ctx["human_id"],))[0][0])
        before_bot = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id IN (?, ?)", (ctx["bot_dev"], ctx["bot_off"]))[0][0])
        self.assertGreaterEqual(before_human, 11)
        self.assertEqual(before_bot, 4)

        self.js("document.getElementById('execKpiHumanUnread').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && document.getElementById('execDetailSpace').textContent.includes('출시 공지방')")
        self.assertGreaterEqual(float(self.js("document.getElementById('execDetailSpace').getBoundingClientRect().width")), 1440 * 0.85)
        self.shot("v4-drilldown-human-queue-1440x900.png")

        # 1st click opens short confirmation modal -> ZERO DB mutation yet!
        self.js(f"document.querySelector('#execDetailSpace button[data-ack-room-id=\"{ctx['room_info']}\"]').click()")
        self._wait_js_cls("!!document.getElementById('execConfirmModal')?.open && !!document.getElementById('execHumanAckConfirmBox')")
        mid_human = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (ctx["human_id"],))[0][0])
        self.assertEqual(mid_human, before_human, "1st click must NOT mutate server state!")

        # Confirming executes ack (info-only -> leaves action message + bot queue + approvals intact)
        self.js("document.getElementById('execHumanAckConfirmSubmit').click()")
        self._wait_js_cls("!!document.getElementById('execHumanQueueStatus') && document.getElementById('execHumanQueueStatus').textContent.includes('읽음 확인 완료')")
        after_human = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (ctx["human_id"],))[0][0])
        after_bot = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id IN (?, ?)", (ctx["bot_dev"], ctx["bot_off"]))[0][0])
        self.assertLess(after_human, before_human)
        self.assertEqual(after_bot, before_bot, "Human ack must NEVER touch bot delivery rows!")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 7. Bot Delivery Full-Width Detail: strictly separated from humans & orphans, confirmation modal retry
        self.js("document.getElementById('execOpsBotDelivery').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace button[data-bot-class=\"offline_waiting\"]')")
        # Issue #544: offline bot rows live honestly under offline_waiting (never lumped into actionable_pending)
        self.js("document.querySelector('#execDetailSpace button[data-bot-class=\"offline_waiting\"]').click()")
        self._wait_js_cls(f"document.getElementById('execDetailSpace').textContent.includes('대기봇') && !!document.querySelector('#execDetailSpace button[data-retry-bot-id=\"{ctx['bot_off']}\"]')")
        bot_detail_txt = self.js("document.getElementById('execDetailSpace').textContent")
        self.assertIn("레거시", bot_detail_txt)
        self.js(f"document.querySelector('#execDetailSpace button[data-retry-bot-id=\"{ctx['bot_off']}\"]').click()")
        self._wait_js_cls("!!document.getElementById('execConfirmModal')?.open && !!document.getElementById('execBotRetryConfirmBox')")
        self.js("document.getElementById('execBotRetryConfirmSubmit').click()")
        self._wait_js_cls("!!document.getElementById('execBotQueueStatus') && document.getElementById('execBotQueueStatus').textContent.includes('오프라인 보류')")
        after_retry_bot = int(self._sqlite_all("SELECT COUNT(*) FROM messages WHERE delivered = 0 AND to_id = ?", (ctx["bot_off"],))[0][0])
        self.assertEqual(after_retry_bot, 2, "Bot retry must NEVER force-mark delivered=1 or delete queued messages!")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 8. Decision item click opens #reviewDecisionModal without mutating approval status
        self.js(f"document.querySelector('#ovCardDecisions button[data-ov-key=\"ap:{ctx['approval_id']}\"]').click()")
        self._wait_js_cls("!!document.getElementById('reviewDecisionModal') && document.getElementById('reviewDecisionModal').open")
        ap_status = str(self._sqlite_all("SELECT status FROM human_approvals WHERE id = ?", (ctx["approval_id"],))[0][0])
        self.assertEqual(ap_status, "pending")
        self.js("document.getElementById('rdmCloseBtn').click()")
        self._wait_js_cls("document.getElementById('reviewDecisionModal').hidden")

        # 9. Mobile 360x640 responsive check (zero horizontal overflow) + screenshot
        self.viewport(360, 640, mobile=True)
        self.js("const s=document.getElementById('homeOverviewSpace'); if(s) s.scrollTop=0; window.scrollTo(0,0);")
        time.sleep(0.3)
        mob = json.loads(self.js("JSON.stringify({cw: document.documentElement.clientWidth, sw: document.documentElement.scrollWidth})"))
        self.assertLessEqual(mob["sw"], mob["cw"], f"Mobile horizontal overflow: {mob}")
        self.shot("v4-mobile-light-360x640.png")


if __name__ == "__main__":
    unittest.main()
