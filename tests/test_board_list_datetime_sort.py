"""Web Board List chronological date/time sort contract.

The Board List view (``boardViewMode === 'list'`` / ``renderBoardListTable``)
must sort rows chronologically by scheduled date/time ascending, using the
chain: linked bot-schedule start -> task ``due_at`` -> fallback
``updated_at``/``created_at``, with unscheduled fallback rows ordered after
the scheduled ones and time-less rows last.

Covers:
1. Static contract in ``40-board-routing.js`` (default sort key, sortable
   column header, schedule index passed to the comparator, route whitelist,
   UI Gate line cap) and the rebuilt ``dashboard.html``.
2. Bun behavioral tests running the pure ``sortBoardTasks`` helper extracted
   from ``00-i18n-pure-helpers-a.js``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOARD_ROUTING_PATH = ROOT / "web" / "dashboard" / "js" / "40-board-routing.js"
ROUTE_OWNER_PATH = ROOT / "web" / "dashboard" / "js" / "40-board-route-owner.js"
PURE_HELPERS_PATH = ROOT / "web" / "dashboard" / "js" / "00-i18n-pure-helpers-a.js"
DASHBOARD_PATH = ROOT / "dashboard.html"

EXTRACTED_FUNCTIONS = (
    "boardTaskLinkedScheduleStartMs",
    "boardTaskDueMs",
    "boardTaskFallbackMs",
    "boardTaskChronoKey",
    "boardTaskChronoLabel",
    "boardLinkedSchedulesByTaskId",
    "boardScheduleIndexSig",
    "sortBoardTasks",
)

# Fixed "now" so the chronological behavior is deterministic.
NOW = "2027-03-02T08:00:00.000Z"
SCHED_1000 = "2027-03-03T10:00:00.000Z"
SCHED_1400 = "2027-03-03T14:00:00.000Z"
SCHED_NEXT_DAY_0900 = "2027-03-04T09:00:00.000Z"
DUE_OVERDUE = "2027-03-01T09:00:00.000Z"
DUE_EARLIER = "2027-03-03T08:00:00.000Z"
DUE_FUTURE = "2027-03-03T09:00:00.000Z"
UPDATED_OLD = "2027-02-27T00:00:00.000Z"
UPDATED_RECENT = "2027-03-02T07:00:00.000Z"


def _iso_ms(iso: str) -> int:
    return int(
        datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000
    )


def _extract_function(js: str, name: str) -> str:
    start = js.index(f"function {name}(")
    candidates = [
        pos
        for pos in (
            js.find("\nfunction ", start + 1),
            js.find("\nconst ", start + 1),
        )
        if pos != -1
    ]
    end = min(candidates) if candidates else len(js)
    return js[start:end].rstrip()


def _run_bun_json(js_body: str) -> dict:
    bun = shutil.which("bun")
    if bun is None:
        raise unittest.SkipTest("bun is required for board list sort behavior tests")
    with tempfile.NamedTemporaryFile(
        "w", suffix=".mjs", encoding="utf-8", delete=True
    ) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


def _behavior_script() -> str:
    helpers_js = PURE_HELPERS_PATH.read_text(encoding="utf-8")
    extracted = "\n".join(_extract_function(helpers_js, name) for name in EXTRACTED_FUNCTIONS)
    return f"""
const BOARD_STATUS_ORDER = ['queued', 'in_progress', 'review', 'done'];
{extracted}
const now = Date.parse({json.dumps(NOW)});
const mk = (id, extra) => Object.assign({{
  id, title: 'Task ' + id, status: 'queued', priority: 'normal',
  updated_at: {json.dumps(UPDATED_OLD)},
}}, extra || {{}});
const tasks = [
  mk(310), mk(311), mk(312),
  mk(313, {{ updated_at: {json.dumps(UPDATED_RECENT)} }}),
  mk(314, {{ updated_at: {json.dumps(UPDATED_RECENT)}, due_at: {json.dumps(DUE_OVERDUE)} }}),
];
const byId = new Map([
  [310, [{{ id: 830, task_id: 310, status: 'pending', scheduled_at: {json.dumps(SCHED_1400)}, duration_min: 60 }}]],
  [311, [{{ id: 831, task_id: 311, status: 'pending', scheduled_at: {json.dumps(SCHED_1000)}, duration_min: 60 }}]],
  [312, [{{ id: 832, task_id: 312, status: 'pending', scheduled_at: {json.dumps(SCHED_NEXT_DAY_0900)}, duration_min: 60 }}]],
]);
const chainTasks = [
  // due_at wins over the (older) updated_at fallback.
  mk(21, {{ updated_at: {json.dumps(UPDATED_OLD)}, due_at: {json.dumps(DUE_FUTURE)} }}),
  // The linked upcoming schedule start (14:00) wins over due_at (09:00).
  mk(22, {{ updated_at: {json.dumps(UPDATED_OLD)}, due_at: {json.dumps(DUE_FUTURE)} }}),
  // A done linked schedule is skipped -> falls back to due_at, then updated.
  mk(23, {{ updated_at: {json.dumps(UPDATED_OLD)}, due_at: {json.dumps(DUE_EARLIER)} }}),
  // An overdue (past) non-done linked schedule is skipped -> fallback bucket.
  mk(24, {{ updated_at: {json.dumps(UPDATED_RECENT)} }}),
];
const chainById = new Map([
  [22, [{{ id: 840, task_id: 22, status: 'pending', scheduled_at: {json.dumps(SCHED_1400)}, duration_min: 60 }}]],
  [23, [{{ id: 841, task_id: 23, status: 'done', scheduled_at: {json.dumps(SCHED_1000)}, duration_min: 60 }}]],
  [24, [{{ id: 842, task_id: 24, status: 'pending', scheduled_at: {json.dumps(DUE_OVERDUE)}, duration_min: 60 }}]],
]);
const noTime = (id) => mk(id, {{ updated_at: '', created_at: '' }});
const timeLess = [noTime(31), noTime(32), noTime(33)];
const legacyTasks = [
  mk(41, {{ title: 'beta', status: 'review', priority: 'high', updated_at: {json.dumps(UPDATED_RECENT)} }}),
  mk(42, {{ title: 'alpha', status: 'queued', priority: 'low', updated_at: {json.dumps(UPDATED_OLD)} }}),
];
const localLabelTasks = [mk(51)];
const localLabelById = new Map([
  [51, [{{ id: 850, task_id: 51, status: 'pending', scheduled_at: '2027-03-03T10:00:00', duration_min: 60 }}]],
]);
const out = {{
  defaultAsc: sortBoardTasks(tasks, 'scheduled', 'asc', byId, now).map(t => t.id),
  scheduledDesc: sortBoardTasks(tasks, 'scheduled', 'desc', byId, now).map(t => t.id),
  chronoKeys: Object.fromEntries(tasks.map(t => {{
    const key = boardTaskChronoKey(t, byId.get(t.id), now);
    return [t.id, key ? String(key.bucket) + ':' + key.ms : null];
  }})),
  chainAsc: sortBoardTasks(chainTasks, 'scheduled', 'asc', chainById, now).map(t => t.id),
  chainKeys: Object.fromEntries(chainTasks.map(t => {{
    const key = boardTaskChronoKey(t, chainById.get(t.id), now);
    return [t.id, key ? String(key.bucket) + ':' + key.ms : null];
  }})),
  timeLessAsc: sortBoardTasks(timeLess, 'scheduled', 'asc', null, now).map(t => t.id),
  labelLocal: boardTaskChronoLabel(localLabelTasks[0], localLabelById, now),
  labelEmpty: boardTaskChronoLabel(timeLess[0], new Map(), now),
  legacyUpdatedDesc: sortBoardTasks(legacyTasks, 'updated', 'desc', null, now).map(t => t.id),
  legacyTitleAsc: sortBoardTasks(legacyTasks, 'title', 'asc', null, now).map(t => t.id),
  legacyStatusAsc: sortBoardTasks(legacyTasks, 'status', 'asc', null, now).map(t => t.id),
  legacyPriorityDesc: sortBoardTasks(legacyTasks, 'priority', 'desc', null, now).map(t => t.id),
  legacyInvalidKeyFallsBack: sortBoardTasks(legacyTasks, 'bogus', 'desc', null, now).map(t => t.id),
}};
console.log(JSON.stringify(out));
"""


class BoardListDatetimeSortStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.board_js = BOARD_ROUTING_PATH.read_text(encoding="utf-8")
        cls.route_owner_js = ROUTE_OWNER_PATH.read_text(encoding="utf-8")
        cls.helpers_js = PURE_HELPERS_PATH.read_text(encoding="utf-8")
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.new_helpers_js = "\n".join(
            _extract_function(cls.helpers_js, name) for name in EXTRACTED_FUNCTIONS[:6]
        )

    def test_module_line_caps_and_trailing_newlines(self) -> None:
        for path in (BOARD_ROUTING_PATH, PURE_HELPERS_PATH):
            text = path.read_text(encoding="utf-8")
            self.assertLess(text.count("\n"), 2500, str(path))
            self.assertTrue(text.endswith("\n"), str(path))

    def test_list_view_defaults_to_chronological_scheduled_sort(self) -> None:
        for source in (self.board_js, self.html):
            label = "dashboard.html" if source is self.html else "40-board-routing.js"
            with self.subTest(source=label):
                self.assertIn("let boardListSort = { key: 'scheduled', dir: 'asc' };", source)
                self.assertIn("makeSortTh('scheduled', t('일정', 'Schedule'))", source)
                self.assertIn(
                    "sortBoardTasks(visibleTasks, boardListSort.key, boardListSort.dir, linkedById)",
                    source,
                )
                self.assertIn("boardTaskChronoLabel(tk, linkedById, Date.now())", source)
                self.assertIn("boardScheduleIndexSig()", source)

    def test_chronological_comparator_contract_in_pure_helpers(self) -> None:
        for token in (
            "function boardTaskChronoKey(task, linkedSchedules, nowMs)",
            "function boardTaskLinkedScheduleStartMs(task, linkedSchedules, nowMs)",
            "function boardTaskDueMs(task)",
            "function boardTaskFallbackMs(task)",
            "function boardTaskChronoLabel(task, linkedSchedulesByTaskId, nowMs)",
            "function boardLinkedSchedulesByTaskId()",
            "function boardScheduleIndexSig()",
            "key === 'scheduled'",
        ):
            self.assertIn(token, self.helpers_js)
        self.assertIn(
            "['title', 'status', 'priority', 'updated', 'scheduled'].includes(sortKey)",
            self.helpers_js,
        )

    def test_route_and_layout_whitelists_accept_scheduled_sort(self) -> None:
        # Route parsing (parseWorkspaceRouteHash / canonicalWorkspaceBoardHash /
        # applyWorkspaceBoardRoute) moved into 40-board-route-owner.js
        # (Stage 5 split); the route-whitelist contract follows that module.
        for source in (self.route_owner_js, self.html):
            self.assertIn(
                "const sm = /^(title|status|priority|updated|scheduled)\\.(asc|desc)$/.exec(value);",
                source,
            )
        self.assertIn("String(values.sort || 'scheduled.asc')", self.route_owner_js)
        self.assertIn("src.sort !== 'scheduled.asc'", self.route_owner_js)
        self.assertIn("(key === 'title' || key === 'scheduled') ? 'asc' : 'desc'", self.board_js)
        self.assertIn(
            "['title', 'status', 'priority', 'updated', 'scheduled'].includes(rawSort.key) ? rawSort.key : 'scheduled'",
            self.board_js,
        )

    def test_dashboard_html_is_rebuilt_from_sources(self) -> None:
        node = shutil.which("node")
        bun = shutil.which("bun")
        if node is None or bun is None:
            self.skipTest("node and bun are required for the dashboard build check")
        for runner in (bun, node):
            proc = subprocess.run(
                [runner, str(ROOT / "scripts" / "build_dashboard.mjs"), "--check"],
                capture_output=True,
                text=True,
                cwd=ROOT,
            )
            self.assertEqual(
                proc.returncode, 0, f"{runner} --check failed: {proc.stderr}"
            )

    def test_new_helpers_have_no_forbidden_writers_or_em_dashes(self) -> None:
        for token in (
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "eval(",
            "state.peers",
            "—",
        ):
            self.assertNotIn(token, self.new_helpers_js)


class BoardListDatetimeSortBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = _run_bun_json(_behavior_script())

    def test_default_scheduled_sort_is_chronological_ascending(self) -> None:
        # Overdue due_at (yesterday) first, then 10:00, 14:00, next-day 09:00,
        # and the fallback-timestamp-only task stays after the scheduled ones.
        self.assertEqual(self.result["defaultAsc"], [314, 311, 310, 312, 313])
        self.assertEqual(self.result["scheduledDesc"], [313, 312, 310, 311, 314])

    def test_chrono_key_buckets(self) -> None:
        keys = self.result["chronoKeys"]
        self.assertEqual(keys["311"], "0:" + str(_iso_ms(SCHED_1000)))
        self.assertEqual(keys["310"], "0:" + str(_iso_ms(SCHED_1400)))
        self.assertEqual(keys["312"], "0:" + str(_iso_ms(SCHED_NEXT_DAY_0900)))
        self.assertEqual(keys["314"], "0:" + str(_iso_ms(DUE_OVERDUE)))
        self.assertEqual(keys["313"], "1:" + str(_iso_ms(UPDATED_RECENT)))

    def test_schedule_start_wins_and_done_or_past_schedules_are_skipped(self) -> None:
        # 23 (done schedule skipped, due 08:00) before 21 (due 09:00); 22's
        # linked schedule 14:00 beats its own due_at 09:00; 24's only linked
        # schedule is in the past, so it drops to the fallback bucket.
        self.assertEqual(self.result["chainAsc"], [23, 21, 22, 24])
        keys = self.result["chainKeys"]
        self.assertEqual(keys["21"], "0:" + str(_iso_ms(DUE_FUTURE)))
        self.assertEqual(keys["22"], "0:" + str(_iso_ms(SCHED_1400)))
        self.assertEqual(keys["23"], "0:" + str(_iso_ms(DUE_EARLIER)))
        self.assertEqual(keys["24"], "1:" + str(_iso_ms(UPDATED_RECENT)))

    def test_time_less_tasks_sort_last_in_id_order(self) -> None:
        self.assertEqual(self.result["timeLessAsc"], [33, 32, 31])

    def test_chrono_labels_render_compact_datetime(self) -> None:
        # Local-time schedule string keeps the label timezone independent.
        self.assertEqual(self.result["labelLocal"], "03/03 10:00")
        self.assertEqual(self.result["labelEmpty"], "")

    def test_legacy_sort_keys_unchanged(self) -> None:
        self.assertEqual(self.result["legacyUpdatedDesc"], [41, 42])
        self.assertEqual(self.result["legacyTitleAsc"], [42, 41])
        self.assertEqual(self.result["legacyStatusAsc"], [42, 41])
        self.assertEqual(self.result["legacyPriorityDesc"], [41, 42])
        # An unknown sort key falls back to the legacy updated comparator.
        self.assertEqual(
            self.result["legacyInvalidKeyFallsBack"], self.result["legacyUpdatedDesc"]
        )


if __name__ == "__main__":
    unittest.main()
