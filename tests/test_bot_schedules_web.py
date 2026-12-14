"""Web Bot Schedule Timeline Dashboard tests (Track 3).

Covers both static HTML/CSS/JS invariants and Bun + linkedom behavioral tests
for the 6 column-0 Schedule Dashboard functions in ``dashboard.html``:
1. ``packScheduleLanes``
2. ``filterScheduleItems``
3. ``validateScheduleDraft``
4. ``buildScheduleCardElement``
5. ``renderScheduleInspectorContent``
6. ``renderScheduleTimelineGrid``
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"

SCHED_JS_START = "// --- Bot Schedule Timeline Dashboard (start) ---"
SCHED_JS_END = "// --- Bot Schedule Timeline Dashboard (end) ---"

FORBIDDEN_TOKENS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "state.peers",
)

COLUMN_0_FUNCTIONS = (
    "packScheduleLanes",
    "filterScheduleItems",
    "validateScheduleDraft",
    "buildScheduleCardElement",
    "createSchedulePanHandler",
    "renderScheduleInspectorContent",
    "renderScheduleTimelineGrid",
)


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_top_level_function(html: str, name: str) -> str:
    lines = html.split("\n")
    starts = [i for i, line in enumerate(lines) if line.startswith(f"function {name}(")]
    if len(starts) != 1:
        raise AssertionError(f"expected exactly one column-0 definition of {name}, found {len(starts)}")
    start = starts[0]
    end = start + 1
    while end < len(lines) and lines[end] != "}":
        end += 1
    if end >= len(lines):
        raise AssertionError(f"could not locate column-0 closing brace for {name}")
    return "\n".join(lines[start : end + 1])


def _extract_schedule_markup(html: str) -> str:
    space = re.search(r'<section id="scheduleSpace"[\s\S]*?</section>', html)
    drawer = re.search(r'<aside id="scheduleInspectorDrawer"[\s\S]*?</aside>', html)
    dialog = re.search(r'<dialog id="scheduleEditDialog"[\s\S]*?</dialog>', html)
    assert space is not None, "dashboard.html missing #scheduleSpace"
    assert drawer is not None, "dashboard.html missing #scheduleInspectorDrawer"
    assert dialog is not None, "dashboard.html missing #scheduleEditDialog"
    return space.group(0) + "\n" + drawer.group(0) + "\n" + dialog.group(0)


def _linkedom_path() -> Path | None:
    candidates = [
        ROOT / "node_modules" / "linkedom",
        Path.home() / ".bun" / "install" / "global" / "node_modules" / "linkedom",
    ]
    bun_install = os.environ.get("BUN_INSTALL")
    if bun_install:
        candidates.append(Path(bun_install) / "install" / "global" / "node_modules" / "linkedom")
    for cand in candidates:
        if (cand / "esm" / "index.js").exists():
            return cand
    return None


def _run_bun_json(js_body: str) -> dict:
    bun = shutil.which("bun")
    if bun is None:
        raise unittest.SkipTest("bun is required for schedule dashboard behavior tests")
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for schedule dashboard behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


def _build_bun_harness(html: str, body: str, extra_functions: tuple[str, ...] = ()) -> str:
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for schedule dashboard behavior tests")
    markup = _extract_schedule_markup(html)
    parts = [
        f"import {{ parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
        "const page = parseHTML('<!doctype html><html><body>' + " + json.dumps(markup) + " + '</body></html>');",
        "const document = page.document;",
        "globalThis.document = document;",
        "const t = (ko, en) => ko;",
    ]
    for fn_name in COLUMN_0_FUNCTIONS:
        parts.append(_extract_top_level_function(html, fn_name))
    for fn_name in extra_functions:
        parts.append(_extract_top_level_function(html, fn_name))
    parts.append(body)
    return "\n\n".join(parts)


class BotScheduleDashboardStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_exact_two_scripts_valid_node_check_and_zero_forbidden_tokens(self) -> None:
        for bad in FORBIDDEN_TOKENS:
            with self.subTest(forbidden=bad):
                self.assertNotIn(bad, self.html)

        scripts = _extract_scripts(self.html)
        self.assertEqual(len(scripts), 2, f"Expected exactly 2 inline <script> tags, got {len(scripts)}")

        node = shutil.which("node")
        if node is not None:
            for idx, script in enumerate(scripts):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, f"Inline script #{idx} failed node --check:\n{proc.stderr}")

        self.assertIn(SCHED_JS_START, self.html)
        self.assertIn(SCHED_JS_END, self.html)
        # Ensure Schedule JS is inside the main IIFE (before closing `})();`)
        self.assertLess(self.html.index(SCHED_JS_END), self.html.rindex("})();"))

    def test_schedule_css_tokens_light_dark_and_zero_banned_styles(self) -> None:
        self.assertIn("body.schedule-mode #workspace", self.html)
        css_start = self.html.index(":root{\n --sched-accent:")
        css_end = self.html.index("</style>", css_start)
        sched_css = self.html[css_start:css_end]

        self.assertNotIn("transition: all", sched_css)
        self.assertNotIn("transition:all", sched_css)
        self.assertNotIn("linear-gradient", sched_css)
        self.assertNotIn("radial-gradient", sched_css)
        self.assertIn("tabular-nums", sched_css)
        self.assertIn("--sched-status-pending:", sched_css)
        self.assertIn("--sched-status-done:", sched_css)
        self.assertIn("--sched-status-hold:", sched_css)
        self.assertIn("--sched-status-deferred:", sched_css)
        self.assertIn(':root[data-theme="light"]', sched_css)
        self.assertIn("prefers-reduced-motion: reduce", sched_css)

    def test_required_schedule_dom_ids_aria_and_wiring_hooks(self) -> None:
        required_ids = (
            "toggleSchedule",
            "toggleScheduleLabel",
            "schedulePendingBadge",
            "scheduleSpace",
            "schedPrevBtn",
            "schedTodayBtn",
            "schedNextBtn",
            "schedRangeLabel",
            "schedViewDayBtn",
            "schedViewWeekBtn",
            "schedAskHubbotBtn",
            "schedAddBtn",
            "schedActiveBotsToggle",
            "schedThemeFilter",
            "schedSearchInput",
            "schedTimeAxis",
            "schedBotRows",
            "schedGrid",
            "schedNowLine",
            "schedNowPill",
            "schedEmptyState",
            "schedEmptyFillBtn",
            "schedEmptyAddBtn",
            "scheduleInspectorDrawer",
            "schedInspStatus",
            "schedInspStatusLabel",
            "schedInspTheme",
            "schedInspTitle",
            "schedInspWhyBox",
            "schedInspWhy",
            "schedDeferForm",
            "schedDeferAt",
            "schedDeferReason",
            "schedInspDeferHistory",
            "schedInspEditBtn",
            "schedInspFollowupBtn",
            "schedInspDeleteBtn",
            "scheduleEditDialog",
            "schedEditForm",
            "schedEditError",
            "schedEditBot",
            "schedEditTheme",
            "schedEditTitleInput",
            "schedEditWhy",
            "schedEditScheduledAt",
            "schedEditDuration",
            "schedEditStatus",
            "schedEditDeferField",
            "schedEditDeferReason",
            "schedEditDetails",
        )
        for elem_id in required_ids:
            with self.subTest(elem_id=elem_id):
                self.assertIn(f'id="{elem_id}"', self.html)

        self.assertIn('id="schedEditError" class="sched-edit-error" role="alert"', self.html)
        self.assertIn('id="toggleSchedule" class="schedule-launch mob-primary" aria-pressed="false"', self.html)
        self.assertIn('aria-label="봇 일정표 열기"', self.html)
        self.assertIn("let scheduleOpen = location.hash === '#schedule';", self.html)
        self.assertIn("onScheduleSnapshotUpdate(displayed)", self.html)
        self.assertIn("if (k === 's') return { action: 'nav_schedule', nextChord: null };", self.html)
        self.assertIn("if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(true, false);", self.html)
        self.assertIn('id="hubbotNeedsYouStalledBtn"', self.html)
        self.assertIn('id="hubbotStalledPopover"', self.html)

        # Verify all pure functions extract cleanly at column 0
        for fn_name in COLUMN_0_FUNCTIONS:
            extracted = _extract_top_level_function(self.html, fn_name)
            self.assertTrue(extracted.startswith(f"function {fn_name}("))
            self.assertTrue(extracted.endswith("}"))


class BotScheduleDashboardBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_pack_schedule_lanes_stacks_overlapping_and_reuses_sequential(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const packed = packScheduleLanes([
  { id: 's1', bot_id: 'bot-a', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60 },
  { id: 's2', bot_id: 'bot-a', scheduled_at: '2026-12-14T01:15:00Z', duration_min: 60 },
  { id: 's3', bot_id: 'bot-a', scheduled_at: '2026-12-14T01:30:00Z', duration_min: 60 },
  { id: 's4', bot_id: 'bot-a', scheduled_at: '2026-12-14T02:00:00Z', duration_min: 30 },
  { id: 's5', bot_id: 'bot-b', scheduled_at: '2026-12-14T00:00:00Z', duration_min: 60 },
  { id: 's6', bot_id: 'bot-b', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60 },
]);
const byId = Object.fromEntries(packed.map(p => [p.id, p]));
console.log(JSON.stringify({ byId }));
""",
        )
        res = _run_bun_json(script)["byId"]
        self.assertEqual(res["s1"]["lane"], 0)
        self.assertEqual(res["s2"]["lane"], 1)
        self.assertEqual(res["s3"]["lane"], 2)
        self.assertEqual(res["s4"]["lane"], 0)  # starts right when s1 ends
        self.assertEqual(res["s1"]["laneCount"], 3)
        self.assertEqual(res["s5"]["lane"], 0)
        self.assertEqual(res["s6"]["lane"], 0)
        self.assertEqual(res["s5"]["laneCount"], 1)

    def test_filter_schedule_items_status_theme_and_query_including_why(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const rows = [
  { id: '1', bot_id: 'bot-a', theme: 'Shipmas 해커톤', title: 'API Key 수령', why: '외부 심사 연동 필수', details: '', status: 'pending' },
  { id: '2', bot_id: 'bot-a', theme: 'Shipmas 해커톤', title: '데모 녹화', why: '제출 영상 확보', details: 'OBS 사용', status: 'done' },
  { id: '3', bot_id: 'bot-b', theme: '보안 점검', title: '토큰 로테이션', why: '분기 감사 대응', details: '', status: 'hold' },
  { id: '4', bot_id: 'bot-b', theme: '보안 점검', title: '방화벽 규칙 리뷰', why: '외부 포트 차단', details: '', status: 'deferred' },
];
console.log(JSON.stringify({
  allIds: filterScheduleItems(rows, { status: 'all' }).map(r => r.id),
  deferredIds: filterScheduleItems(rows, { status: 'deferred' }).map(r => r.id),
  themeIds: filterScheduleItems(rows, { theme: 'Shipmas 해커톤' }).map(r => r.id),
  whyQueryIds: filterScheduleItems(rows, { query: '분기 감사' }).map(r => r.id),
  combinedIds: filterScheduleItems(rows, { status: 'done', theme: 'Shipmas 해커톤', query: 'obs' }).map(r => r.id),
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["allIds"], ["1", "2", "3", "4"])
        self.assertEqual(res["deferredIds"], ["4"])
        self.assertEqual(res["themeIds"], ["1", "2"])
        self.assertEqual(res["whyQueryIds"], ["3"])
        self.assertEqual(res["combinedIds"], ["2"])

    def test_validate_schedule_draft_rejects_invalid_and_normalizes_valid(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', name: '헌터' }, { id: 'sera', name: '세라' }];
const base = {
  bot_id: 'hunter',
  theme: 'Shipmas 해커톤',
  title: 'API Key 수령',
  why: '실시간 결제 연동 테스트를 위해 반드시 필요',
  scheduled_at: '2026-12-14T10:00:00+09:00',
};
console.log(JSON.stringify({
  validDefaultDur: validateScheduleDraft(base, bots),
  blankWhy: validateScheduleDraft({ ...base, why: '   ' }, bots),
  blankTitle: validateScheduleDraft({ ...base, title: '' }, bots),
  blankTheme: validateScheduleDraft({ ...base, theme: '' }, bots),
  unknownBot: validateScheduleDraft({ ...base, bot_id: 'ghost' }, bots),
  tooShort: validateScheduleDraft({ ...base, duration_min: 10 }, bots),
  tooLong: validateScheduleDraft({ ...base, duration_min: 2000 }, bots),
  nonInt: validateScheduleDraft({ ...base, duration_min: 30.5 }, bots),
}));
""",
        )
        res = _run_bun_json(script)
        self.assertTrue(res["validDefaultDur"]["ok"])
        self.assertEqual(res["validDefaultDur"]["normalized"]["duration_min"], 60)
        self.assertEqual(res["validDefaultDur"]["normalized"]["status"], "pending")
        self.assertEqual(res["validDefaultDur"]["normalized"]["updated_by"], "human")
        self.assertEqual(res["validDefaultDur"]["normalized"]["scheduled_at"], "2026-12-14T01:00:00.000Z")

        for key, field in (
            ("blankWhy", "why"),
            ("blankTitle", "title"),
            ("blankTheme", "theme"),
            ("unknownBot", "bot_id"),
            ("tooShort", "duration_min"),
            ("tooLong", "duration_min"),
            ("nonInt", "duration_min"),
        ):
            with self.subTest(case=key):
                self.assertFalse(res[key]["ok"])
                self.assertIn(field, res[key]["fieldErrors"])

    def test_render_schedule_timeline_grid_day_week_cards_deferred_empty_and_click(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [
  { id: 'bot-idle-off', alias: 'Zeta', status: 'offline', role: 'ops' },
  { id: 'bot-idle-on', alias: 'Alpha', status: 'online', role: 'qa' },
  { id: 'bot-busy', alias: '헌터', status: 'online', role: 'dev' },
];
const schedules = [
  { id: 'sc-1', bot_id: 'bot-busy', theme: 'Shipmas 해커톤', title: 'API Key 수령', why: '연동 필수', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' },
  { id: 'sc-2', bot_id: 'bot-busy', theme: 'Shipmas 해커톤', title: '배포 검증', why: '무중단 확인', scheduled_at: '2026-12-14T01:30:00Z', duration_min: 90, status: 'deferred', defer_reason: '키 발급 지연' },
  { id: 'sc-3', bot_id: 'bot-busy', theme: '정기 점검', title: '로그 정리', why: '디스크 절약', scheduled_at: '2026-12-14T04:00:00Z', duration_min: 60, status: 'done' },
  { id: 'sc-4', bot_id: 'bot-busy', theme: '정기 점검', title: '알림 튜닝', why: '오탐 감소', scheduled_at: '2026-12-14T05:00:00Z', duration_min: 60, status: 'hold' },
];
const clicked = [];
const dblClicked = [];
const space = document.getElementById('scheduleSpace');
const dayMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z'), selectedId: 'sc-2' },
  {
    onSelect: item => clicked.push(item.id),
    onSlotDblClick: (botId, slotIso) => dblClicked.push({ botId, slotIso }),
  }
);
const axisCellsDay = space.querySelectorAll('#schedTimeAxis .sched-time-axis-cell').length;
const botRowOrder = Array.from(space.querySelectorAll('#schedBotRows .sched-bot-row')).map(n => n.getAttribute('data-bot-id'));
const cards = Array.from(space.querySelectorAll('#schedGrid .sched-card'));
const cardInfo = cards.map(c => ({
  id: c.getAttribute('data-schedule-id'),
  cls: c.className,
  text: c.textContent,
  aria: c.getAttribute('aria-label'),
}));
cards[0].click();
const firstSlot = space.querySelector('#schedGrid .sched-slot');
firstSlot.dispatchEvent(new page.window.Event('dblclick'));
const nowHiddenDay = document.getElementById('schedNowLine').hidden;
const nowPillDay = document.getElementById('schedNowPill').textContent;
const emptyHiddenWithCards = document.getElementById('schedEmptyState').hidden;

// Switch to Week view
const weekMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'week', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {}
);
const axisCellsWeek = space.querySelectorAll('#schedTimeAxis .sched-time-axis-cell').length;
const frameViewWeek = space.querySelector('.sched-timeline-frame').getAttribute('data-sched-view');

// Render empty state
const emptyMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules: [] },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {}
);
const emptyHiddenWhenEmpty = document.getElementById('schedEmptyState').hidden;
const hasEmptyFillCta = Boolean(document.getElementById('schedEmptyFillBtn'));

console.log(JSON.stringify({
  dayMeta,
  axisCellsDay,
  botRowOrder,
  cardInfo,
  clicked,
  dblClickedCount: dblClicked.length,
  nowHiddenDay,
  nowPillDay,
  emptyHiddenWithCards,
  weekMeta,
  axisCellsWeek,
  frameViewWeek,
  emptyMeta,
  emptyHiddenWhenEmpty,
  hasEmptyFillCta,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["axisCellsDay"], 72)
        self.assertEqual(res["dayMeta"]["renderedCards"], 4)
        # Bots with schedules first, then online, then offline
        self.assertEqual(res["botRowOrder"], ["bot-busy", "bot-idle-on", "bot-idle-off"])
        by_id = {c["id"]: c for c in res["cardInfo"]}
        self.assertIn("sched-st-pending", by_id["sc-1"]["cls"])
        self.assertIn("sched-st-deferred", by_id["sc-2"]["cls"])
        self.assertIn("is-selected", by_id["sc-2"]["cls"])
        self.assertIn("↪", by_id["sc-2"]["text"])
        self.assertIn("sched-st-done", by_id["sc-3"]["cls"])
        self.assertIn("sched-st-hold", by_id["sc-4"]["cls"])
        self.assertIn("Shipmas 해커톤", by_id["sc-1"]["aria"])
        self.assertEqual(res["clicked"], ["sc-1"])
        self.assertEqual(res["dblClickedCount"], 1)
        self.assertFalse(res["nowHiddenDay"])
        self.assertEqual(res["nowPillDay"], "11:30")  # 02:30Z == 11:30 Asia/Seoul
        self.assertTrue(res["emptyHiddenWithCards"])
        self.assertEqual(res["axisCellsWeek"], 9)
        self.assertEqual(res["frameViewWeek"], "week")
        self.assertEqual(res["emptyMeta"]["renderedCards"], 0)
        self.assertFalse(res["emptyHiddenWhenEmpty"])
        self.assertTrue(res["hasEmptyFillCta"])

    def test_pack_schedule_lanes_min_visual_min_stacks_adjacent_30min_cards(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const items = [
  { id: 'a1', bot_id: 'bot-a', scheduled_at: '2026-12-14T08:00:00Z', duration_min: 30 }, // 17:00 KST
  { id: 'a2', bot_id: 'bot-a', scheduled_at: '2026-12-14T08:30:00Z', duration_min: 30 }, // 17:30 KST
  { id: 'a3', bot_id: 'bot-a', scheduled_at: '2026-12-14T09:00:00Z', duration_min: 30 }, // 18:00 KST
];
const packedVisual = Object.fromEntries(packScheduleLanes(items, { minVisualMin: 52 }).map(p => [p.id, p]));
const packedDefault = Object.fromEntries(packScheduleLanes(items).map(p => [p.id, p]));
console.log(JSON.stringify({ packedVisual, packedDefault }));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["packedVisual"]["a1"]["lane"], 0)
        self.assertEqual(res["packedVisual"]["a2"]["lane"], 1)
        self.assertEqual(res["packedVisual"]["a3"]["lane"], 0)
        self.assertEqual(res["packedVisual"]["a1"]["laneCount"], 2)
        # Default (no minVisualMin) preserves 100% backward-compatible sequential lane reuse
        self.assertEqual(res["packedDefault"]["a1"]["lane"], 0)
        self.assertEqual(res["packedDefault"]["a2"]["lane"], 0)
        self.assertEqual(res["packedDefault"]["a1"]["laneCount"], 1)

    def test_multiday_continuous_day_strip_boundaries_cards_2line_and_tooltip(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: '헌터', status: 'online', role: 'dev' }];
const schedules = [
  { id: 'yday', bot_id: 'hunter', theme: '전날 점검', title: '어제 야간 배치 모니터링', why: '전날 데이터 확인', scheduled_at: '2026-12-13T12:00:00Z', duration_min: 60, status: 'done' }, // 12/13 21:00 KST
  { id: 'tday', bot_id: 'hunter', theme: 'Shipmas 해커톤', title: '실시간 결제 연동 API 키 발급 및 테스트', why: '데모 필수', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' }, // 12/14 10:00 KST
  { id: 'tmrw', bot_id: 'hunter', theme: '내일 일정', title: '최종 제출 전 성능 회귀 점검', why: '안정성 확보', scheduled_at: '2026-12-15T00:00:00Z', duration_min: 60, status: 'hold' }, // 12/15 09:00 KST
  { id: 'edge', bot_id: 'hunter', theme: '야간 경계', title: '자정 직전 마감 백업', why: '오버플로우 방지 검증', scheduled_at: '2026-12-15T14:30:00Z', duration_min: 30, status: 'pending' }, // 12/15 23:30 KST
];
const space = document.getElementById('scheduleSpace');
const meta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {}
);
const axis = space.querySelector('#schedTimeAxis');
const frame = space.querySelector('.sched-timeline-frame');
const dayBands = Array.from(axis.querySelectorAll('.sched-day-band')).map(el => ({
  key: el.getAttribute('data-day-key'),
  boundary: el.getAttribute('data-day-boundary'),
  text: el.textContent,
}));
const boundaryAxisCells = axis.querySelectorAll('.sched-time-axis-cell[data-day-boundary="1"]').length;
const boundarySlots = space.querySelectorAll('#schedGrid .sched-slot[data-day-boundary="1"]').length;
const totalSlots = space.querySelectorAll('#schedGrid .sched-slot').length;
const cards = Object.fromEntries(Array.from(space.querySelectorAll('#schedGrid .sched-card')).map(c => [
  c.getAttribute('data-schedule-id'),
  {
    left: parseFloat(c.style.left),
    width: parseFloat(c.style.width),
    height: parseFloat(c.style.height),
    titleAttr: c.title,
    timeText: c.querySelector('.sched-card-time')?.textContent || '',
    themeText: c.querySelector('.sched-card-theme')?.textContent || '',
    titleText: c.querySelector('.sched-card-title')?.textContent || '',
  },
]));
console.log(JSON.stringify({
  meta,
  axisGridCols: axis.style.gridTemplateColumns,
  frameMinWidth: frame.style.minWidth,
  dayBands,
  boundaryAxisCells,
  boundarySlots,
  totalSlots,
  cards,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["totalSlots"], 72)
        self.assertEqual(res["axisGridCols"], "repeat(72, 180px)")
        self.assertEqual(res["frameMinWidth"], "13156px")
        self.assertEqual(len(res["dayBands"]), 3)
        self.assertEqual([b["key"] for b in res["dayBands"]], ["2026-12-13", "2026-12-14", "2026-12-15"])
        self.assertIn("오늘", res["dayBands"][1]["text"])
        self.assertEqual(res["boundaryAxisCells"], 3)
        self.assertEqual(res["boundarySlots"], 2)  # midnight dividers between day0/day1 and day1/day2
        cards = res["cards"]
        self.assertEqual(set(cards.keys()), {"yday", "tday", "tmrw", "edge"})
        self.assertLess(cards["yday"]["left"], cards["tday"]["left"])
        self.assertLess(cards["tday"]["left"], cards["tmrw"]["left"])
        self.assertLessEqual(cards["edge"]["left"] + cards["edge"]["width"], 12960)
        self.assertEqual(cards["tday"]["height"], 56)
        self.assertEqual(cards["tday"]["timeText"], "10:00")
        self.assertEqual(cards["tday"]["themeText"], "Shipmas 해커톤")
        self.assertIn("실시간 결제 연동", cards["tday"]["titleText"])
        self.assertIn("[Shipmas 해커톤]", cards["tday"]["titleAttr"])
        self.assertIn("10:00–11:00", cards["tday"]["titleAttr"])
        self.assertIn("미완료", cards["tday"]["titleAttr"])

    def test_active_bots_only_toggle_filters_empty_bots_with_empty_fallback(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [
  { id: 'bot-busy', alias: '헌터', status: 'online' },
  { id: 'bot-idle-1', alias: '세라', status: 'online' },
  { id: 'bot-idle-2', alias: '미라', status: 'offline' },
];
const schedules = [
  { id: 's1', bot_id: 'bot-busy', theme: '개발', title: '테스트 작성', why: '품질 확보', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' },
];
const space = document.getElementById('scheduleSpace');
const activeOnlyMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', activeBotsOnly: true },
  {}
);
const activeOnlyRows = Array.from(space.querySelectorAll('#schedBotRows .sched-bot-row')).map(n => n.getAttribute('data-bot-id'));

const allMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', activeBotsOnly: false },
  {}
);
const allRows = Array.from(space.querySelectorAll('#schedBotRows .sched-bot-row')).map(n => n.getAttribute('data-bot-id'));

const emptyFallbackMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules: [] },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', activeBotsOnly: true },
  {}
);
const emptyFallbackRows = Array.from(space.querySelectorAll('#schedBotRows .sched-bot-row')).map(n => n.getAttribute('data-bot-id'));
console.log(JSON.stringify({ activeOnlyMeta, activeOnlyRows, allMeta, allRows, emptyFallbackMeta, emptyFallbackRows }));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["activeOnlyRows"], ["bot-busy"])
        self.assertEqual(res["activeOnlyMeta"]["activeBotCount"], 1)
        self.assertEqual(res["activeOnlyMeta"]["totalBotCount"], 3)
        self.assertEqual(len(res["allRows"]), 3)
        self.assertEqual(len(res["emptyFallbackRows"]), 3)

    def test_create_schedule_pan_handler_drag_suppresses_click_and_small_move_allows_click(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const scroller = document.getElementById('schedTimelineScroll');
const card = document.createElement('button');
card.type = 'button';
card.className = 'sched-card';
let cardClicks = 0;
scroller.appendChild(card);
scroller.scrollLeft = 500;

let now = 1000;
const handler = createSchedulePanHandler(scroller, { nowFn: () => now, thresholdPx: 5, suppressClickMs: 220 });
card.addEventListener('click', () => {
  if (handler.isClickSuppressed()) return;
  cardClicks += 1;
});

const fire = (target, type, props) => {
  const ev = new page.window.Event(type, { bubbles: true, cancelable: true });
  Object.assign(ev, props || {});
  target.dispatchEvent(ev);
  return ev;
};

// 1) Real drag (> 5px): pans scrollLeft, adds is-panning, suppresses click right after mouseup
fire(card, 'pointerdown', { button: 0, pointerType: 'mouse', clientX: 200 });
fire(scroller, 'pointermove', { clientX: 140 });
const panningDuringDrag = scroller.classList.contains('is-panning');
const scrollAfterDrag = scroller.scrollLeft;
fire(scroller, 'pointerup', { clientX: 140 });
const panningAfterDrag = scroller.classList.contains('is-panning');
const suppressedImmediately = handler.isClickSuppressed();
const clickEvDuringSuppress = fire(card, 'click', {});
const clicksWhileSuppressed = cardClicks;

// 2) After suppression window expires, normal click works
now += 250;
const clickEvAfterWindow = fire(card, 'click', {});
const clicksAfterWindow = cardClicks;

// 3) Tiny pointer jitter (<= 5px): never pans, does NOT suppress click
fire(card, 'pointerdown', { button: 0, pointerType: 'mouse', clientX: 300 });
fire(scroller, 'pointermove', { clientX: 297 });
const panningOnSmallMove = scroller.classList.contains('is-panning');
fire(scroller, 'pointerup', { clientX: 297 });
const suppressedOnSmallMove = handler.isClickSuppressed();
const clickEvAfterSmallMove = fire(card, 'click', {});
const clicksAfterSmallMove = cardClicks;

// 4) Shift + Wheel pans horizontally
fire(scroller, 'wheel', { shiftKey: true, deltaY: 120, deltaX: 0 });
const scrollAfterShiftWheel = scroller.scrollLeft;

handler.destroy();
console.log(JSON.stringify({
  panningDuringDrag,
  scrollAfterDrag,
  panningAfterDrag,
  suppressedImmediately,
  clickDefaultPreventedDuringSuppress: clickEvDuringSuppress.defaultPrevented,
  clicksWhileSuppressed,
  clickDefaultPreventedAfterWindow: clickEvAfterWindow.defaultPrevented,
  clicksAfterWindow,
  panningOnSmallMove,
  suppressedOnSmallMove,
  clickDefaultPreventedAfterSmallMove: clickEvAfterSmallMove.defaultPrevented,
  clicksAfterSmallMove,
  scrollAfterShiftWheel,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertTrue(res["panningDuringDrag"])
        self.assertEqual(res["scrollAfterDrag"], 560)
        self.assertFalse(res["panningAfterDrag"])
        self.assertTrue(res["suppressedImmediately"])
        self.assertTrue(res["clickDefaultPreventedDuringSuppress"])
        self.assertEqual(res["clicksWhileSuppressed"], 0)
        self.assertFalse(res["clickDefaultPreventedAfterWindow"])
        self.assertEqual(res["clicksAfterWindow"], 1)
        self.assertFalse(res["panningOnSmallMove"])
        self.assertFalse(res["suppressedOnSmallMove"])
        self.assertFalse(res["clickDefaultPreventedAfterSmallMove"])
        self.assertEqual(res["clicksAfterSmallMove"], 2)
        self.assertEqual(res["scrollAfterShiftWheel"], 680)

    def test_hubbot_stalled_tasks_chip_popover_and_actions(self) -> None:
        bar_start = self.html.index('<div id="hubbotNeedsYouBar"')
        bar_end = self.html.index('<div class="ktm-log-wrap">', bar_start)
        bar_markup = self.html[bar_start:bar_end]
        linkedom = _linkedom_path()
        if linkedom is None:
            self.skipTest("linkedom is required for HubBot Needs-You behavior tests")
        fn_names = (
            "hubBotPlainObject",
            "hubBotCount",
            "normalizeHubBotBriefing",
            "hubBotBriefingSummaryText",
            "closeHubBotStalledPopover",
            "renderHubBotStalledPopover",
            "hubBotStalledPopoverCallbacks",
            "renderHubBotNeedsYouBar",
        )
        parts = [
            f"import {{ parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
            "const page = parseHTML('<!doctype html><html><body>' + " + json.dumps(bar_markup) + " + '</body></html>');",
            "const document = page.document;",
            "globalThis.document = document;",
            "const $ = id => document.getElementById(id);",
            "const t = (ko, en) => ko;",
            "const text = value => value == null ? '' : String(value);",
            "const setKubBtnLabel = (idOrEl, lbl) => { const el = typeof idOrEl === 'string' ? $(idOrEl) : idOrEl; if (!el) return; const s = el.querySelector('.kub-lbl'); if (s) s.textContent = lbl; else el.textContent = lbl; };",
            "const syncChatQuickToolsBellDot = () => {};",
            "const hubBotNeedsBarVisible = () => true;",
            "const hubBotSnapshotNumber = () => 0;",
            "const hubBotMemoriesCache = [];",
            "const hubBotMissionsCache = [];",
            "const hubBotRoutinesCache = [];",
            "const inspected = [];",
            "const openedRooms = [];",
            "const openTaskInspector = (id, btn) => inspected.push({ id, hasBtn: Boolean(btn) });",
            "const openMessengerRoom = (roomId, opts) => openedRooms.push({ roomId, opts });",
            "let hubBotBriefingCache = null;",
        ]
        for fn in fn_names:
            parts.append(_extract_top_level_function(self.html, fn))
        parts.append(r"""
const numericBriefing = normalizeHubBotBriefing({ stalled_tasks: 1, needs_you_count: 1 });
const fullBriefing = normalizeHubBotBriefing({
  needs_you_count: 1,
  stalled_tasks: [
    { id: 49, title: '결제 Webhook 타임아웃 복구', room_id: 'task:49', assignee_names: ['헌터', '세라'], idle_minutes: 42 },
  ],
});
hubBotBriefingCache = fullBriefing;
renderHubBotNeedsYouBar();

const stalledBtn = $('hubbotNeedsYouStalledBtn');
const popover = $('hubbotStalledPopover');

// Wire click toggle & Esc close identically to dashboard
stalledBtn.addEventListener('click', () => {
  if (!popover.hidden) { closeHubBotStalledPopover(false); return; }
  const b = normalizeHubBotBriefing(hubBotBriefingCache || {});
  renderHubBotStalledPopover(popover, b.stalled_task_items, hubBotStalledPopoverCallbacks());
  popover.hidden = false;
  stalledBtn.setAttribute('aria-expanded', 'true');
});
document.addEventListener('keydown', ev => {
  if ((ev.key === 'Escape' || ev.key === 'Esc') && !popover.hidden) closeHubBotStalledPopover(true);
});

const btnHiddenBefore = stalledBtn.hidden;
const btnText = stalledBtn.textContent.trim();
const btnTitle = stalledBtn.title;
const popHiddenInitial = popover.hidden;

// Click chip -> reveals task #49 details
stalledBtn.click();
const popHiddenAfterOpen = popover.hidden;
const ariaExpandedOpen = stalledBtn.getAttribute('aria-expanded');
const popText = popover.textContent;

// Click "업무 보기" -> calls openTaskInspector(49, btn) and closes popover
popover.querySelector('[data-stalled-action="inspect"]').click();
const popHiddenAfterInspect = popover.hidden;

// Re-open & click "대화방" -> calls openMessengerRoom('task:49', { explicitJump: true })
stalledBtn.click();
popover.querySelector('[data-stalled-action="room"]').click();
const popHiddenAfterRoom = popover.hidden;

// Re-open & press Escape -> closes popover
stalledBtn.click();
const escEv = new page.window.Event('keydown', { bubbles: true, cancelable: true });
escEv.key = 'Escape';
document.dispatchEvent(escEv);
const popHiddenAfterEsc = popover.hidden;
const ariaExpandedAfterEsc = stalledBtn.getAttribute('aria-expanded');

console.log(JSON.stringify({
  numericItems: numericBriefing.stalled_task_items,
  fullItems: fullBriefing.stalled_task_items,
  btnHiddenBefore,
  btnText,
  btnTitle,
  popHiddenInitial,
  popHiddenAfterOpen,
  ariaExpandedOpen,
  popText,
  popHiddenAfterInspect,
  popHiddenAfterRoom,
  popHiddenAfterEsc,
  ariaExpandedAfterEsc,
  inspected,
  openedRooms,
}));
""")
        res = _run_bun_json("\n\n".join(parts))
        self.assertEqual(res["numericItems"], [])
        self.assertEqual(len(res["fullItems"]), 1)
        self.assertEqual(res["fullItems"][0]["id"], 49)
        self.assertEqual(res["fullItems"][0]["assignee_names"], ["헌터", "세라"])
        self.assertEqual(res["fullItems"][0]["idle_minutes"], 42)
        self.assertFalse(res["btnHiddenBefore"])
        self.assertEqual(res["btnText"], "멈춘 업무 1")
        self.assertIn("결제 Webhook 타임아웃 복구", res["btnTitle"])
        self.assertTrue(res["popHiddenInitial"])
        self.assertFalse(res["popHiddenAfterOpen"])
        self.assertEqual(res["ariaExpandedOpen"], "true")
        self.assertIn("#49", res["popText"])
        self.assertIn("결제 Webhook 타임아웃 복구", res["popText"])
        self.assertIn("헌터, 세라", res["popText"])
        self.assertIn("42분 무응답", res["popText"])
        self.assertTrue(res["popHiddenAfterInspect"])
        self.assertEqual(res["inspected"], [{"id": 49, "hasBtn": True}])
        self.assertTrue(res["popHiddenAfterRoom"])
        self.assertEqual(res["openedRooms"], [{"roomId": "task:49", "opts": {"explicitJump": True}}])
        self.assertTrue(res["popHiddenAfterEsc"])
        self.assertEqual(res["ariaExpandedAfterEsc"], "false")

    def test_render_schedule_inspector_content_why_deferral_and_status_switcher(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: '헌터' }];
const item = {
  id: 'sc-99',
  bot_id: 'hunter',
  theme: 'Shipmas 해커톤',
  title: 'API Key 수령',
  why: '실시간 결제 연동과 최종 데모 검증을 위해 반드시 오늘 확보해야 함',
  details: '파트너 포털 담당자에게 14시 재확인',
  scheduled_at: '2026-12-14T05:00:00Z',
  duration_min: 45,
  status: 'deferred',
  deferred_from: '2026-12-13T05:00:00Z',
  defer_reason: '파트너사 승인 지연',
  task_id: 42,
  room_id: 'grp:shipmas',
  managed_by: 'hubbot',
  updated_by: 'human',
  updated_at: '2026-12-14T01:00:00Z',
};
const events = [];
const meta = renderScheduleInspectorContent(item, bots, 'Asia/Seoul', {
  onStatusChange: (it, st) => events.push({ type: 'status', id: it.id, st }),
  onDeferSubmit: (it, patch) => events.push({ type: 'defer', id: it.id, patch }),
});
const drawer = document.getElementById('scheduleInspectorDrawer');
const activeBtns = Array.from(drawer.querySelectorAll('.sched-status-btn[aria-pressed="true"]')).map(b => b.getAttribute('data-sched-status'));

// Click "done" -> immediate status callback
drawer.querySelector('.sched-status-btn[data-sched-status="done"]').click();
// Click "deferred" -> opens inline defer form
drawer.querySelector('.sched-status-btn[data-sched-status="deferred"]').click();
const deferFormVisible = !document.getElementById('schedDeferForm').hidden;
document.getElementById('schedDeferAt').value = '2026-12-15T14:00';
document.getElementById('schedDeferReason').value = '일정 재조정';
document.getElementById('schedDeferForm').dispatchEvent(new page.window.Event('submit', { cancelable: true }));

console.log(JSON.stringify({
  meta,
  theme: document.getElementById('schedInspTheme').textContent,
  title: document.getElementById('schedInspTitle').textContent,
  whyHidden: document.getElementById('schedInspWhyBox').hidden,
  whyText: document.getElementById('schedInspWhy').textContent,
  botText: document.getElementById('schedInspBot').textContent,
  taskText: document.getElementById('schedInspTaskId').textContent,
  roomText: document.getElementById('schedInspRoomId').textContent,
  deferHistory: document.getElementById('schedInspDeferHistory').textContent,
  activeBtns,
  deferFormVisible,
  events,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["meta"]["status"], "deferred")
        self.assertTrue(res["meta"]["hasDeferHistory"])
        self.assertEqual(res["theme"], "Shipmas 해커톤")
        self.assertEqual(res["title"], "API Key 수령")
        self.assertFalse(res["whyHidden"])
        self.assertIn("최종 데모 검증", res["whyText"])
        self.assertEqual(res["botText"], "헌터")
        self.assertEqual(res["taskText"], "#42")
        self.assertEqual(res["roomText"], "grp:shipmas")
        self.assertIn("파트너사 승인 지연", res["deferHistory"])
        self.assertEqual(res["activeBtns"], ["deferred"])
        self.assertTrue(res["deferFormVisible"])
        self.assertEqual(res["events"][0], {"type": "status", "id": "sc-99", "st": "done"})
        self.assertEqual(res["events"][1]["type"], "defer")
        self.assertEqual(res["events"][1]["patch"]["defer_reason"], "일정 재조정")

    def test_handle_linear_shortcut_gs_preserves_existing_chords(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const g = handleLinearShortcut('g', null, false);
console.log(JSON.stringify({
  gs: handleLinearShortcut('s', g.nextChord, false),
  gb: handleLinearShortcut('b', g.nextChord, false),
  gt: handleLinearShortcut('t', g.nextChord, false),
  j: handleLinearShortcut('j', null, false),
  focused: handleLinearShortcut('s', g.nextChord, true),
}));
""",
            extra_functions=("handleLinearShortcut",),
        )
        res = _run_bun_json(script)
        self.assertEqual(res["gs"]["action"], "nav_schedule")
        self.assertEqual(res["gb"]["action"], "nav_board")
        self.assertEqual(res["gt"]["action"], "nav_topology")
        self.assertEqual(res["j"]["action"], "nav_next")
        self.assertIsNone(res["focused"]["action"])


if __name__ == "__main__":
    unittest.main()
