"""Dedicated S3/S4 regression tests for task schedule chips and per-bot load.

The suite combines live broker API tests, static dashboard contracts, Bun/linkedom
behavior tests, and syntax/security checks for the opt-in schedule pagination,
cross-task dedup guard, complete task-schedule index cache, board/list chips, and
sweep-line per-bot timeline load summary.
"""

from __future__ import annotations

import html as html_lib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from tests import test_bot_schedules as schedule_base

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
BROKER_PATH = ROOT / "broker.remote-hub.ts"

LEGACY_KEYS = {"ok", "timezone", "schedules", "bots", "counts", "themes"}
FORBIDDEN_TOKENS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function")


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_styles(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<style\b[^>]*>([\s\S]*?)</style>", html, re.IGNORECASE)]


def _extract_top_level_function(html: str, name: str) -> str:
    lines = html.split("\n")
    pattern = re.compile(rf"^(?:async\s+)?function {re.escape(name)}\(")
    starts = [i for i, line in enumerate(lines) if pattern.match(line)]
    if len(starts) != 1:
        raise AssertionError(f"expected exactly one column-0 definition of {name}, found {len(starts)}")
    start = starts[0]
    end = start + 1
    while end < len(lines) and lines[end] != "}":
        end += 1
    if end >= len(lines):
        raise AssertionError(f"could not locate column-0 closing brace for {name}")
    return "\n".join(lines[start : end + 1])


def _extract_balanced_js(src: str, anchor: str) -> str:
    idx = src.find(anchor)
    if idx < 0:
        raise AssertionError(f"Could not locate JS anchor: {anchor!r}")
    brace_start = (idx + len(anchor) - 1) if anchor.endswith("{") else src.index("{", idx)
    depth = 0
    in_str: str | None = None
    escaped = False
    for i in range(brace_start, len(src)):
        ch = src[i]
        if in_str is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                if end < len(src) and src[end] == ";":
                    end += 1
                return src[idx:end]
    raise AssertionError(f"Unbalanced braces starting from {anchor!r}")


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


def _run_bun_json(js_body: str, timeout: float = 30.0) -> dict:
    bun = shutil.which("bun")
    if bun is None:
        raise unittest.SkipTest("bun is required for dashboard behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False, timeout=timeout)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout[-1200:]}")
    lines = proc.stdout.strip().splitlines()
    if not lines:
        raise AssertionError(f"Bun script produced no output:\n{proc.stderr}")
    return json.loads(lines[-1])


def _extract_schedule_markup(html: str) -> str:
    space = re.search(r'<section id="scheduleSpace"[\s\S]*?</section>', html)
    drawer = re.search(r'<aside id="scheduleInspectorDrawer"[\s\S]*?</aside>', html)
    dialog = re.search(r'<dialog id="scheduleEditDialog"[\s\S]*?</dialog>', html)
    assert space is not None, "dashboard.html missing #scheduleSpace"
    assert drawer is not None, "dashboard.html missing #scheduleInspectorDrawer"
    assert dialog is not None, "dashboard.html missing #scheduleEditDialog"
    return space.group(0) + "\n" + drawer.group(0) + "\n" + dialog.group(0)


def _build_linkedom_harness(html: str, function_names: tuple[str, ...], body: str, *, prelude: str = "", markup: bool = True) -> str:
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for dashboard behavior tests")
    markup_src = _extract_schedule_markup(html) if markup else "<main id=\"testRoot\"></main>"
    parts = [
        f"import {{ parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
        "const page = parseHTML('<!doctype html><html><body>' + " + json.dumps(markup_src) + " + '</body></html>');",
        "const document = page.document;",
        "globalThis.document = document;",
        "globalThis.window = page.window;",
    ]
    if prelude:
        parts.append(prelude)
    for fn_name in function_names:
        parts.append(_extract_top_level_function(html, fn_name))
    parts.append(body)
    return "\n\n".join(parts)


def _fn_source(html: str, name: str) -> str:
    return _extract_top_level_function(html, name)


class BrokerPaginationAndCrossTaskDedupTests(schedule_base.BotScheduleTestCase):
    def _bulk_insert_schedules(self, bot_id: str, rows: list[dict]) -> None:
        now = schedule_base._now_iso()
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.executemany(
                "INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, "
                "deferred_from, defer_reason, task_id, room_id, source, created_by, updated_by, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, '', ?, NULL, 'hubbot', 'test', 'test', ?, ?)",
                [
                    (
                        bot_id,
                        row["theme"],
                        row["title"],
                        row.get("why", "pagination fixture"),
                        row.get("details", ""),
                        row["scheduled_at"],
                        row.get("duration_min", 60),
                        row.get("status", "pending"),
                        row.get("task_id"),
                        now,
                        now,
                    )
                    for row in rows
                ],
            )
            conn.commit()
        finally:
            conn.close()

    def test_legacy_exact_six_keys_and_valid_cursor_pair_is_ignored_without_paginate(self) -> None:
        bot_id = self.create_peer("LegacyPageBot")
        first = self.create_schedule(bot_id, title="legacy one", scheduled_at="2027-01-15T06:00:00Z")
        second = self.create_schedule(bot_id, title="legacy two", scheduled_at="2027-01-15T07:00:00Z")

        plain = self.get_schedules()
        query = urllib.parse.urlencode({"after_scheduled_at": first["scheduled_at"], "after_id": first["id"]})
        status, with_cursor = self.request("GET", f"/api/schedules?{query}")
        self.assertEqual(status, 200, with_cursor)

        self.assertEqual(set(plain.keys()), LEGACY_KEYS)
        self.assertEqual(set(with_cursor.keys()), LEGACY_KEYS)
        self.assertNotIn("has_more", plain)
        self.assertNotIn("next_cursor", plain)
        self.assertEqual(with_cursor, plain)
        self.assertEqual([row["id"] for row in plain["schedules"]], [first["id"], second["id"]])

    def test_paginate_drains_filtered_tied_matches_and_keeps_metadata_stable(self) -> None:
        bot_id = self.create_peer("PaginationBot")
        rows: list[dict] = []
        for idx in range(510):
            rows.append(
                {
                    "theme": "NoiseTheme",
                    "title": f"noise {idx:03d}",
                    "scheduled_at": f"2027-01-10T{idx % 12:02d}:00:00Z",
                }
            )
        for idx in range(510):
            rows.append(
                {
                    "theme": "PaginationNeedle",
                    "title": f"needle {idx:03d}",
                    "scheduled_at": "2027-01-15T06:00:00.000Z",
                }
            )
        self._bulk_insert_schedules(bot_id, rows)

        base_params = {"paginate": 1, "theme": "PaginationNeedle", "limit": 500}
        first = self.get_schedules(**base_params)
        self.assertEqual(set(first.keys()), LEGACY_KEYS | {"has_more", "next_cursor"})
        self.assertEqual(len(first["schedules"]), 500)
        self.assertTrue(first["has_more"])
        self.assertIsNotNone(first["next_cursor"])
        self.assertEqual(first["counts"]["total"], 510)
        self.assertEqual(first["themes"], ["PaginationNeedle"])
        self.assertTrue(all(row["theme"] == "PaginationNeedle" for row in first["schedules"]))
        self.assertTrue(all(row["scheduled_at"] == "2027-01-15T06:00:00.000Z" for row in first["schedules"]))

        cursor = first["next_cursor"]
        second = self.get_schedules(
            paginate=1,
            theme="PaginationNeedle",
            limit=500,
            after_scheduled_at=cursor["after_scheduled_at"],
            after_id=cursor["after_id"],
        )
        self.assertEqual(len(second["schedules"]), 10)
        self.assertFalse(second["has_more"])
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(second["counts"], first["counts"])
        self.assertEqual(second["themes"], first["themes"])

        drained = first["schedules"] + second["schedules"]
        ids = [row["id"] for row in drained]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids, sorted(ids))
        self.assertEqual([int(row["title"].split()[-1]) for row in drained], list(range(510)))

    def test_paginate_counts_and_themes_are_computed_before_status_filtering(self) -> None:
        bot_id = self.create_peer("StatusMetadataBot")
        self.create_schedule(bot_id, theme="MetaTheme", title="pending one", status="pending", scheduled_at="2027-01-15T06:00:00Z")
        self.create_schedule(bot_id, theme="MetaTheme", title="pending two", status="pending", scheduled_at="2027-01-15T07:00:00Z")
        done = self.create_schedule(bot_id, theme="MetaTheme", title="done one", status="done", scheduled_at="2027-01-15T08:00:00Z")
        payload = self.get_schedules(paginate=1, bot_id=bot_id, status="done", limit=1)
        self.assertEqual([row["id"] for row in payload["schedules"]], [done["id"]])
        self.assertFalse(payload["has_more"])
        self.assertEqual(payload["counts"]["total"], 3)
        self.assertEqual(payload["counts"]["pending"], 2)
        self.assertEqual(payload["counts"]["done"], 1)
        self.assertEqual(payload["themes"], ["MetaTheme"])

    def test_paginate_cursor_pair_validation(self) -> None:
        bot_id = self.create_peer("CursorValidationBot")
        row = self.create_schedule(bot_id)
        valid_time = urllib.parse.quote(row["scheduled_at"], safe="")
        cases = (
            f"paginate=1&after_scheduled_at={valid_time}",
            "paginate=1&after_id=1",
            "paginate=1&after_id=",
            "paginate=1&after_scheduled_at=",
            "paginate=1&after_scheduled_at=&after_id=",
            f"paginate=1&after_scheduled_at=not-a-date&after_id={row['id']}",
            f"paginate=1&after_scheduled_at={valid_time}&after_id=0",
            f"paginate=1&after_scheduled_at={valid_time}&after_id=abc",
        )
        for query in cases:
            with self.subTest(query=query):
                status, payload = self.request("GET", f"/api/schedules?{query}")
                self.assertEqual(status, 400, payload)
        for query in ("after_id=", "after_scheduled_at=", "after_scheduled_at=&after_id="):
            with self.subTest(query=query, mode="legacy"):
                status, payload = self.request("GET", f"/api/schedules?{query}")
                self.assertEqual(status, 200, payload)
                self.assertEqual(set(payload.keys()), LEGACY_KEYS)

    def test_cross_task_dedup_a_b_b_and_unlinked_retry(self) -> None:
        bot_id = self.create_peer("CrossTaskBot")
        base = self.schedule_body(
            bot_id,
            theme="Shipmas 해커톤",
            title="API Key 수령",
            scheduled_at="2027-01-15T06:00:00Z",
        )
        st_ta, ta_payload = self.request("POST", "/api/tasks", {"title": "cross task A", "assignees": [bot_id]})
        self.assertEqual(st_ta, 201, ta_payload)
        task_a = ta_payload["task"]["id"]
        st_tb, tb_payload = self.request("POST", "/api/tasks", {"title": "cross task B", "assignees": [bot_id]})
        self.assertEqual(st_tb, 201, tb_payload)
        task_b = tb_payload["task"]["id"]
        body_a = {**base, "task_id": task_a}
        body_b = {**base, "task_id": task_b, "scheduled_at": "2027-01-15T07:00:00Z"}
        body_b_retry = {**base, "task_id": task_b, "scheduled_at": "2027-01-15T08:00:00Z", "details": "retry update"}

        status_a, payload_a = self.request("POST", "/api/schedules", body_a)
        self.assertEqual(status_a, 201, payload_a)
        row_a = payload_a["schedule"]
        status_b, payload_b = self.request("POST", "/api/schedules", body_b)
        self.assertEqual(status_b, 201, payload_b)
        row_b = payload_b["schedule"]
        self.assertNotEqual(row_a["id"], row_b["id"])

        status_retry, payload_retry = self.request("POST", "/api/schedules", body_b_retry)
        self.assertEqual(status_retry, 200, payload_retry)
        self.assertEqual(payload_retry["schedule"]["id"], row_b["id"])
        self.assertEqual(payload_retry["schedule"]["task_id"], task_b)
        self.assertEqual(payload_retry["schedule"]["details"], "retry update")
        rows = self.sqlite_all("SELECT id, task_id FROM bot_schedules ORDER BY id")
        self.assertEqual(len(rows), 2)
        self.assertEqual({tuple(row) for row in rows}, {(row_a["id"], task_a), (row_b["id"], task_b)})

        unlinked = self.schedule_body(
            bot_id,
            theme="Unlinked Theme",
            title="Unlinked Title",
            scheduled_at="2027-01-15T06:30:00Z",
        )
        status_u1, payload_u1 = self.request("POST", "/api/schedules", unlinked)
        self.assertEqual(status_u1, 201, payload_u1)
        unlinked_retry = {**unlinked, "scheduled_at": "2027-01-15T07:30:00Z"}
        status_u2, payload_u2 = self.request("POST", "/api/schedules", unlinked_retry)
        self.assertEqual(status_u2, 200, payload_u2)
        self.assertEqual(payload_u2["schedule"]["id"], payload_u1["schedule"]["id"])
        self.assertIsInstance(payload_u2["schedule"]["task_id"], int)
        self.assertEqual(payload_u2["schedule"]["task_id"], payload_u1["schedule"]["task_id"])
        count = self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE theme = 'Unlinked Theme'")[0][0]
        self.assertEqual(count, 1)


class StaticContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.broker = BROKER_PATH.read_text(encoding="utf-8")
        cls.scripts = _extract_scripts(cls.html)
        cls.main_js = cls.scripts[1]
        cls.css = "\n".join(_extract_styles(cls.html))
        cls.create_card_js = _extract_balanced_js(cls.main_js, "const createBoardCard = tk => {")
        cls.list_fn = _extract_top_level_function(cls.html, "renderBoardListTable")
        cls.sync_fn = _extract_top_level_function(cls.html, "syncTaskScheduleIndex")
        cls.timeline_fn = _extract_top_level_function(cls.html, "renderScheduleTimelineGrid")
        cls.agenda_fn = _extract_top_level_function(cls.html, "renderScheduleAgendaList")
        cls.compute_load_fn = _extract_top_level_function(cls.html, "computeBotScheduleLoad")

    def test_zero_forbidden_dom_sinks_and_two_scripts_pass_node_check(self) -> None:
        for token in FORBIDDEN_TOKENS:
            self.assertNotIn(token, self.html)
        self.assertEqual(len(self.scripts), 2)
        node = shutil.which("node")
        self.assertIsNotNone(node)
        for idx, script in enumerate(self.scripts):
            with self.subTest(script=idx):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_broker_query_shape_is_filtered_js_pagination_not_raw_limit(self) -> None:
        start = self.broker.index("function queryBotSchedules(")
        end = self.broker.index("\nfunction botSchedulesSummary", start)
        query_fn = self.broker[start:end]
        self.assertIn('const paginate = input.paginate === "1"', query_fn)
        self.assertIn("after_scheduled_at and after_id must be supplied together", query_fn)
        self.assertIn("SELECT * FROM bot_schedules ORDER BY scheduled_at ASC, id ASC", query_fn)
        self.assertNotRegex(query_fn, r"LIMIT\s+501|limit\s+501")
        self.assertLess(query_fn.index("const baseRows = rows.filter"), query_fn.index("const hasMore"))
        self.assertLess(query_fn.index("const baseRows = rows.filter"), query_fn.index("botScheduleCounts(baseRows)"))
        self.assertIn("payload.has_more = hasMore", query_fn)
        self.assertIn("payload.next_cursor = hasMore && last", query_fn)
        route_start = self.broker.index('case "/api/schedules":', self.broker.index("if (method === \"GET\")"))
        route = self.broker[route_start : route_start + 900]
        for param in ("paginate", "after_scheduled_at", "after_id"):
            self.assertIn(param, route)

    def test_task_schedule_index_cache_contract_and_wiring(self) -> None:
        self.assertIn("taskScheduleIndex: { status: 'idle', key: null, byTaskId: new Map(), requestGen: 0 }", self.html)
        key_fn = _extract_top_level_function(self.html, "taskScheduleIndexKeyFromSummary")
        self.assertIn("summary.updated_at", key_fn)
        self.assertNotIn("latest_updated_at", key_fn)
        self.assertIn("paginate: '1', limit: '500'", self.sync_fn)
        self.assertIn("idx.requestGen !== gen", self.sync_fn)
        self.assertIn("idx.status = 'error'", self.sync_fn)
        self.assertIn("idx.byTaskId = byTaskId", self.sync_fn)
        self.assertNotIn("st.schedules", self.sync_fn)
        self.assertLess(self.sync_fn.index("if (total === 0)"), self.sync_fn.index("await api"))
        self.assertEqual(len(re.findall(r"renderBoardIfOpen\(\)", self.sync_fn)), 2)
        snapshot_fn = _extract_top_level_function(self.html, "onScheduleSnapshotUpdate")
        self.assertIn("void syncTaskScheduleIndex(summary)", snapshot_fn)
        board_mode = _extract_balanced_js(self.main_js, "function setBoardMode(open, pushUrl = true) {")
        self.assertIn("void syncTaskScheduleIndex(displayed.schedules_summary)", board_mode)

    def test_board_card_and_list_chip_placement_without_footer_or_network_regression(self) -> None:
        chip_snippet = "const schedChip = createTaskScheduleChipButton(tk);"
        self.assertIn(chip_snippet, self.create_card_js)
        self.assertIn("if (schedChip) metaLeft.append(schedChip);", self.create_card_js)
        self.assertNotIn("task-tags", self.create_card_js)
        self.assertNotIn("/api/schedules", self.create_card_js)
        self.assertIn("if (ev.target.closest('button, input, label, a, summary, details, .task-acts, .task-followup-form, .task-select-cb')) return;", self.create_card_js)
        self.assertIn("if ((ev.key === 'Enter' || ev.key === ' ') && ev.target === card)", self.create_card_js)
        self.assertIn("ev.altKey && !ev.ctrlKey && !ev.metaKey", self.create_card_js)
        chip_pos = self.create_card_js.index(chip_snippet)
        acts_pos = self.create_card_js.index("const acts = el('div','task-acts');")
        self.assertLess(chip_pos, acts_pos)
        for group in ("task-act-group--comm", "task-act-group--status", "task-act-group--manage"):
            self.assertIn(group, self.create_card_js)

        self.assertIn(chip_snippet, self.list_fn)
        self.assertIn("if (schedChip) tdTitle.append(schedChip);", self.list_fn)
        self.assertIn("tr.append(tdCb, tdTitle, tdStatus, tdPrio, tdAssignees, tdSched, tdUpdated);", self.list_fn)
        append_args = re.search(r"tr\.append\((tdCb[^;]+)\);", self.list_fn)
        self.assertIsNotNone(append_args)
        self.assertEqual(len([part.strip() for part in append_args.group(1).split(",")]), 7)
        self.assertIn(".task-sched-chip{", self.css)
        self.assertIn(".task-sched-chip--unscheduled", self.css)
        self.assertIn(".task-sched-chip.is-overdue", self.css)

    def test_schedule_dialog_and_chip_static_contract(self) -> None:
        open_dialog = _extract_top_level_function(self.html, "openScheduleEditDialog")
        self.assertIn("populateScheduleEditOptions();", open_dialog)
        self.assertIn("Object.prototype.hasOwnProperty.call(prefill, 'bot_id')", open_dialog)
        self.assertIn("$('schedEditTitleInput')).value", open_dialog.replace(" ", "")) if False else None
        self.assertIn("$('schedEditTitleInput')", open_dialog)
        self.assertIn("formEl.dataset.taskId", open_dialog)
        self.assertIn("delete formEl.dataset.taskId", open_dialog)
        self.assertIn("const prefillTaskId = !existing", open_dialog)
        self.assertIn("if (!dlg.open) dlg.showModal();", open_dialog)
        self.assertIn("schedEditTitleInput') && typeof $('schedEditTitleInput').focus", open_dialog)
        self.assertIn("...(linkedTaskId ? { task_id: linkedTaskId } : {})", self.html)
        self.assertIn("body: JSON.stringify(check.normalized)", self.html)
        create_chip = _extract_top_level_function(self.html, "createTaskScheduleChipButton")
        self.assertIn("event.stopPropagation()", create_chip)
        self.assertIn("openTaskScheduleFromChip(chip.schedule, btn)", create_chip)
        self.assertIn("openTaskScheduleCreateFromChip(task)", create_chip)
        open_sched = _extract_top_level_function(self.html, "openTaskScheduleFromChip")
        self.assertIn("st.anchorDate = new Date(startMs)", open_sched)
        self.assertIn("openScheduleInspector(item, triggerEl)", open_sched)
        self.assertIn("#schedule", open_sched)
        create_sched = _extract_top_level_function(self.html, "openTaskScheduleCreateFromChip")
        self.assertIn("openScheduleEditDialog(null, {", create_sched)
        self.assertIn("task_id: task.id", create_sched)
        self.assertIn("bot_id: '',", create_sched)

    def test_timeline_load_layout_css_and_static_ordering_contract(self) -> None:
        self.assertIn(".sched-bot-load{order:10;flex:1 0 100%", self.css)
        self.assertIn(".sched-bot-load-text{flex:1 1 100%;min-width:0;white-space:normal;overflow-wrap:anywhere}", self.css)
        self.assertIn(".sched-bot-overlap-pill", self.css)
        self.assertIn(".sched-agenda-load-strip", self.css)
        self.assertIn(".sched-agenda-load-item", self.css)
        self.assertIn("rowHeight += 22", self.timeline_fn)
        self.assertIn("row.style.minHeight = rowHeight + 'px'", self.timeline_fn)
        self.assertIn("gridRow.style.height = rowHeight + 'px'", self.timeline_fn)
        self.assertIn("getBoundingClientRect", self.timeline_fn)
        self.assertIn("pair.grid.style.height = syncedHeight + 'px'", self.timeline_fn)
        self.assertIn("computeBotScheduleLoad", self.timeline_fn)
        self.assertIn("const loadComplete = st.isComplete !== false", self.timeline_fn)
        self.assertIn("_t('확인 중…', 'Checking…')", self.timeline_fn)
        self.assertIn("_t('여유', 'Free')", self.timeline_fn)
        self.assertIn("if (loadComplete && stats.overlapMin > 0)", self.timeline_fn)
        self.assertIn("loadEl.title", self.timeline_fn)
        self.assertIn("aria-label", self.timeline_fn)

        empty_block = self.agenda_fn.index("if (!prepared.length)")
        empty_return = self.agenda_fn.index("return { renderedCards: 0, dayCount: 0", empty_block)
        strip_pos = self.agenda_fn.index("if (loadSummary) {")
        day_loop = self.agenda_fn.index("for (const entry of prepared)")
        self.assertLess(empty_return, strip_pos)
        self.assertLess(strip_pos, day_loop)
        self.assertIn("targetEl.replaceChildren();", self.agenda_fn[:empty_block])
        self.assertIn("targetEl.appendChild(strip)", self.agenda_fn)
        self.assertNotIn("minVisualMin", self.compute_load_fn)
        self.assertIn("status !== 'deferred'", self.compute_load_fn)
        self.assertIn("entry.events.sort((a, b) => (a.atMs - b.atMs) || (a.delta - b.delta))", self.compute_load_fn)
        self.assertIn("conflictCount += activeCount", self.compute_load_fn)
        self.assertIn("Math.round(overlapMs / 60000)", self.compute_load_fn)


class PureScheduleFunctionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_compute_bot_schedule_load_sweep_line_contract(self) -> None:
        fn = _extract_top_level_function(self.html, "computeBotScheduleLoad")
        body = f"""
{fn}
const iso = s => new Date('2027-01-15T' + s + ':00.000Z').toISOString();
const rows = [
 {{ bot_id: 'doneBot', scheduled_at: iso('09:30'), duration_min: 60, status: 'done' }},
 {{ bot_id: 'planBot', scheduled_at: iso('10:00'), duration_min: 60, status: 'pending' }},
 {{ bot_id: 'planBot', scheduled_at: iso('11:00'), duration_min: 30, status: 'hold' }},
 {{ bot_id: 'planBot', scheduled_at: iso('11:30'), duration_min: 15, status: 'deferred' }},
 {{ bot_id: 'touchBot', scheduled_at: iso('10:00'), duration_min: 60, status: 'pending' }},
 {{ bot_id: 'touchBot', scheduled_at: iso('11:00'), duration_min: 60, status: 'pending' }},
 {{ bot_id: 'tripleBot', scheduled_at: iso('10:00'), duration_min: 60, status: 'pending' }},
 {{ bot_id: 'tripleBot', scheduled_at: iso('10:00'), duration_min: 60, status: 'pending' }},
 {{ bot_id: 'tripleBot', scheduled_at: iso('10:00'), duration_min: 60, status: 'pending' }},
 {{ bot_id: 'crossA', scheduled_at: iso('10:00'), duration_min: 60, status: 'pending' }},
 {{ bot_id: 'crossB', scheduled_at: iso('10:00'), duration_min: 60, status: 'pending' }},
 {{ bot_id: 'rawBot', scheduled_at: iso('10:00'), duration_min: 5, status: 'pending' }},
 {{ bot_id: 'badBot', scheduled_at: 'not-a-date', duration_min: 60, status: 'pending' }},
 {{ bot_id: 'zeroBot', scheduled_at: iso('10:00'), duration_min: 0, status: 'pending' }},
];
const rangeStart = Date.parse(iso('10:00'));
const rangeEnd = Date.parse(iso('12:00'));
const out = computeBotScheduleLoad(rows, rangeStart, rangeEnd);
console.log(JSON.stringify(out));
"""
        result = _run_bun_json(body)
        by_bot = result["byBot"]
        self.assertNotIn("badBot", by_bot)
        self.assertNotIn("zeroBot", by_bot)
        self.assertEqual(by_bot["doneBot"]["doneMin"], 30)
        self.assertEqual(by_bot["doneBot"]["scheduledMin"], 0)
        self.assertEqual(by_bot["planBot"]["doneMin"], 0)
        self.assertEqual(by_bot["planBot"]["scheduledMin"], 105)
        self.assertEqual(by_bot["planBot"]["overlapMin"], 0)
        self.assertEqual(by_bot["planBot"]["conflictCount"], 0)
        self.assertEqual(by_bot["touchBot"]["scheduledMin"], 120)
        self.assertEqual(by_bot["touchBot"]["overlapMin"], 0)
        self.assertEqual(by_bot["touchBot"]["conflictCount"], 0)
        self.assertEqual(by_bot["tripleBot"]["scheduledMin"], 180)
        self.assertEqual(by_bot["tripleBot"]["overlapMin"], 60)
        self.assertEqual(by_bot["tripleBot"]["conflictCount"], 3)
        self.assertEqual(by_bot["crossA"]["conflictCount"], 0)
        self.assertEqual(by_bot["crossB"]["conflictCount"], 0)
        self.assertEqual(by_bot["crossA"]["overlapMin"], 0)
        self.assertEqual(by_bot["crossB"]["overlapMin"], 0)
        self.assertEqual(by_bot["rawBot"]["scheduledMin"], 5)
        self.assertEqual(result["overall"]["conflictCount"], 3)
        self.assertEqual(result["overall"]["overlapMin"], 60)

    def test_compute_bot_schedule_load_deferred_counts_scheduled_but_never_overlaps(self) -> None:
        fn = _extract_top_level_function(self.html, "computeBotScheduleLoad")
        body = f"""
{fn}
const rows = [
 {{ bot_id: 'b', scheduled_at: '2027-01-15T10:00:00.000Z', duration_min: 60, status: 'deferred' }},
 {{ bot_id: 'b', scheduled_at: '2027-01-15T10:00:00.000Z', duration_min: 60, status: 'deferred' }},
 {{ bot_id: 'b', scheduled_at: '2027-01-15T10:30:00.000Z', duration_min: 60, status: 'hold' }},
];
console.log(JSON.stringify(computeBotScheduleLoad(rows, Date.parse('2027-01-15T10:00:00.000Z'), Date.parse('2027-01-15T12:00:00.000Z')).byBot.b));
"""
        stats = _run_bun_json(body)
        self.assertEqual(stats["scheduledMin"], 180)
        self.assertEqual(stats["overlapMin"], 0)
        self.assertEqual(stats["conflictCount"], 0)

    def test_compute_task_schedule_chip_selection_and_no_false_unscheduled(self) -> None:
        fn = _extract_top_level_function(self.html, "computeTaskScheduleChip")
        body = f"""
{fn}
const task = {{ id: 7, status: 'in_progress', title: 'chip task' }};
const localIso = (h, min=0) => new Date(2027, 0, 15, h, min).toISOString();
const now = new Date(2027, 0, 15, 12, 0).getTime();
const s = (id, h, min, duration, status, taskId=7) => {{ const scheduled_at = localIso(h, min); return {{ id, task_id: taskId, status, scheduled_at, duration_min: duration, title: 's' + id }}; }};
const linked = [s(1, 14, 0, 60, 'deferred'), s(2, 15, 0, 60, 'pending'), s(3, 13, 0, 60, 'pending', 8), s(4, 10, 0, 60, 'done')];
const overdue = [s(5, 8, 0, 60, 'pending'), s(6, 10, 0, 60, 'pending'), s(7, 11, 0, 60, 'deferred')];
const out = {{
 doneTask: computeTaskScheduleChip({{ ...task, status: 'done' }}, linked, 'ready', now, true),
 cancelledTask: computeTaskScheduleChip({{ ...task, status: 'cancelled' }}, linked, 'ready', now, true),
 idle: computeTaskScheduleChip(task, [], 'idle', now, true),
 loading: computeTaskScheduleChip(task, [], 'loading', now, true),
 error: computeTaskScheduleChip(task, [], 'error', now, true),
 unscheduled: computeTaskScheduleChip(task, [], 'ready', now, true),
 selected: computeTaskScheduleChip(task, linked, 'ready', now, true),
 overdue: computeTaskScheduleChip(task, overdue, 'ready', now, true),
 english: computeTaskScheduleChip(task, linked, 'ready', now, false),
 relabel: computeTaskScheduleChip(task, linked, 'ready', new Date(2027, 0, 16, 12, 0).getTime(), true),
}};
console.log(JSON.stringify(out));
"""
        out = _run_bun_json(body)
        self.assertIsNone(out["doneTask"])
        self.assertIsNone(out["cancelledTask"])
        for key in ("idle", "loading", "error"):
            self.assertIsNone(out[key])
        self.assertEqual(out["unscheduled"], {"kind": "unscheduled", "label_ko": "일정 미배정", "label_en": "Unscheduled"})
        selected = out["selected"]
        self.assertEqual(selected["kind"], "scheduled")
        self.assertEqual(selected["scheduleId"], 2)
        self.assertEqual(selected["schedule"]["id"], 2)
        self.assertFalse(selected["overdue"])
        self.assertEqual(selected["label_ko"], "오늘 15:00")
        self.assertEqual(selected["label_en"], "Today 15:00")
        self.assertEqual(out["english"]["label_en"], "Today 15:00")
        overdue = out["overdue"]
        self.assertEqual(overdue["scheduleId"], 6)
        self.assertTrue(overdue["overdue"])
        self.assertTrue(overdue["label_ko"].startswith("기한 지남 "))
        relabel = out["relabel"]
        self.assertTrue(relabel["overdue"])
        self.assertEqual(relabel["scheduleId"], 2)


class TaskScheduleIndexBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _harness(self) -> str:
        names = (
            "getScheduleState",
            "getTaskScheduleIndexState",
            "taskScheduleIndexKeyFromSummary",
            "syncTaskScheduleIndex",
        )
        prelude = "var _scheduleStateStore = null;\nlet renderCount = 0;\nfunction renderBoardIfOpen() { renderCount += 1; }"
        body = r"""
const calls = [];
const pending = [];
let queue = [];
let failNext = false;
async function api(path) {
 calls.push(path);
 if (failNext) { failNext = false; throw new Error('forced failure'); }
 if (queue.length) return queue.shift();
 return await new Promise(resolve => pending.push(resolve));
}
const out = {};
const idx0 = await syncTaskScheduleIndex({ total: 0, pending: 0, updated_at: null });
out.zero = { status: idx0.status, size: idx0.byTaskId.size, calls: calls.length, key: idx0.key };
const schedA = { id: 1, task_id: 7, status: 'pending', scheduled_at: '2027-01-15T15:00:00.000Z', duration_min: 60 };
const schedB = { id: 2, task_id: 8, status: 'pending', scheduled_at: '2027-01-15T16:00:00.000Z', duration_min: 30 };
queue = [
 { ok: true, schedules: [schedA], counts: { total: 2 }, has_more: true, next_cursor: { after_scheduled_at: schedA.scheduled_at, after_id: 1 } },
 { ok: true, schedules: [schedB], counts: { total: 2 }, has_more: false, next_cursor: null },
];
const beforeCalls = calls.length;
const ready = await syncTaskScheduleIndex({ total: 2, pending: 2, updated_at: 'u1' });
out.ready = {
 status: ready.status,
 key: ready.key,
 tasks: Array.from(ready.byTaskId.keys()).sort((a, b) => a - b),
 sizes: Array.from(ready.byTaskId.values()).map(rows => rows.length),
 pageCalls: calls.slice(beforeCalls),
 schedulesUntouched: getScheduleState().schedules.length,
};
const repeatCalls = calls.length;
await syncTaskScheduleIndex({ total: 2, pending: 2, updated_at: 'u1' });
out.repeatAddedCalls = calls.length - repeatCalls;
// Stale generation: A begins, B supersedes it, then A resolves first.
queue = [];
const staleStart = calls.length;
const pA = syncTaskScheduleIndex({ total: 3, pending: 3, updated_at: 'stale-A' });
const pB = syncTaskScheduleIndex({ total: 4, pending: 4, updated_at: 'fresh-B' });
pending[0]({ ok: true, schedules: [90, 901, 902].map(id => ({ id, task_id: id, status: 'pending', scheduled_at: '2027-01-15T01:00:00.000Z' })), counts: { total: 3 }, has_more: false, next_cursor: null });
await pA;
pending[1]({ ok: true, schedules: [91, 911, 912, 913].map(id => ({ id, task_id: id, status: 'pending', scheduled_at: '2027-01-15T02:00:00.000Z' })), counts: { total: 4 }, has_more: false, next_cursor: null });
await pB;
const idxAfterStale = getTaskScheduleIndexState();
out.stale = {
 key: idxAfterStale.key,
 status: idxAfterStale.status,
 tasks: Array.from(idxAfterStale.byTaskId.keys()),
 calls: calls.slice(staleStart),
};
queue = [
 { ok: true, schedules: [{ id: 31, task_id: 31, status: 'pending', scheduled_at: '2027-01-15T03:00:00.000Z' }], counts: { total: 1 }, next_cursor: null },
];
await syncTaskScheduleIndex({ total: 1, pending: 1, updated_at: 'missing-has-more' });
out.missingHasMore = { status: getTaskScheduleIndexState().status, key: getTaskScheduleIndexState().key };
queue = [
 { ok: true, schedules: [{ id: 32, task_id: 32, status: 'pending', scheduled_at: '2027-01-15T04:00:00.000Z' }], counts: { total: 2 }, has_more: false, next_cursor: null },
];
await syncTaskScheduleIndex({ total: 1, pending: 1, updated_at: 'count-mismatch' });
out.countMismatch = { status: getTaskScheduleIndexState().status, key: getTaskScheduleIndexState().key };
const page500 = Array.from({ length: 500 }, (_, i) => ({ id: i + 1, task_id: i + 1, status: 'pending', scheduled_at: '2027-01-15T05:00:00.000Z' }));
const row501 = { id: 501, task_id: 501, status: 'pending', scheduled_at: '2027-01-15T06:00:00.000Z' };
const movedRow1 = { id: 1, task_id: 1, status: 'pending', scheduled_at: '2027-01-15T06:00:00.000Z' };
queue = [
 { ok: true, schedules: page500, counts: { total: 501 }, has_more: true, next_cursor: { after_scheduled_at: '2027-01-15T05:00:00.000Z', after_id: 500 } },
 { ok: true, schedules: [row501, movedRow1], counts: { total: 501 }, has_more: false, next_cursor: null },
];
await syncTaskScheduleIndex({ total: 501, pending: 501, updated_at: 'duplicate-move' });
out.duplicateMove = { status: getTaskScheduleIndexState().status, key: getTaskScheduleIndexState().key, size: getTaskScheduleIndexState().byTaskId.size };
queue = [
 { ok: true, schedules: page500, counts: { total: 501 }, has_more: true, next_cursor: { after_scheduled_at: '2027-01-15T05:00:00.000Z', after_id: 500 } },
 { ok: true, schedules: [row501], counts: { total: 502 }, has_more: false, next_cursor: null },
];
await syncTaskScheduleIndex({ total: 501, pending: 501, updated_at: 'count-drift' });
out.countDrift = { status: getTaskScheduleIndexState().status, key: getTaskScheduleIndexState().key, size: getTaskScheduleIndexState().byTaskId.size };
failNext = true;
await syncTaskScheduleIndex({ total: 5, pending: 5, updated_at: 'err' });
out.error = { status: getTaskScheduleIndexState().status, key: getTaskScheduleIndexState().key };
out.renderCount = renderCount;
console.log(JSON.stringify(out));
"""
        parts = [prelude]
        for name in names:
            parts.append(_extract_top_level_function(self.html, name))
        parts.append(body)
        return "\n\n".join(parts)

    def test_complete_index_cache_pagination_reuse_stale_error_and_zero_total(self) -> None:
        out = _run_bun_json(self._harness())
        self.assertEqual(out["zero"], {"status": "ready", "size": 0, "calls": 0, "key": "0:"})
        self.assertEqual(out["ready"]["status"], "ready")
        self.assertEqual(out["ready"]["key"], "2:u1")
        self.assertEqual(out["ready"]["tasks"], [7, 8])
        self.assertEqual(out["ready"]["sizes"], [1, 1])
        self.assertEqual(len(out["ready"]["pageCalls"]), 2)
        self.assertIn("paginate=1", out["ready"]["pageCalls"][0])
        self.assertIn("limit=500", out["ready"]["pageCalls"][0])
        self.assertIn("after_scheduled_at=", out["ready"]["pageCalls"][1])
        self.assertIn("after_id=1", out["ready"]["pageCalls"][1])
        self.assertEqual(out["ready"]["schedulesUntouched"], 0)
        self.assertEqual(out["repeatAddedCalls"], 0)
        self.assertEqual(out["stale"]["key"], "4:fresh-B")
        self.assertEqual(out["stale"]["status"], "ready")
        self.assertEqual(out["stale"]["tasks"], [91, 911, 912, 913])
        self.assertEqual(out["missingHasMore"], {"status": "error", "key": "1:missing-has-more"})
        self.assertEqual(out["countMismatch"], {"status": "error", "key": "1:count-mismatch"})
        self.assertEqual(out["duplicateMove"], {"status": "error", "key": "501:duplicate-move", "size": 0})
        self.assertEqual(out["countDrift"], {"status": "error", "key": "501:count-drift", "size": 0})
        self.assertEqual(out["error"]["status"], "error")
        self.assertEqual(out["error"]["key"], "5:err")
        self.assertGreaterEqual(out["renderCount"], 3)


class ChipAndDialogBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_chip_dom_rendering_click_stoppropagation_and_prefill_action(self) -> None:
        prelude = r"""
const t = (ko, en) => ko;
let idx = { status: 'ready', byTaskId: new Map() };
function getTaskScheduleIndexState() { return idx; }
const calls = { openScheduled: [], create: [] };
function openTaskScheduleFromChip(item, btn) { calls.openScheduled.push({ id: item && item.id, same: btn && btn.className }); }
function openTaskScheduleCreateFromChip(task) { calls.create.push({ id: task && task.id, title: task && task.title }); }
"""
        body = r"""
const task = { id: 7, status: 'in_progress', title: 'chip dom task' };
const sched = { id: 44, task_id: 7, status: 'pending', scheduled_at: new Date(Date.now() + 3600000).toISOString(), duration_min: 45 };
const out = {};
idx.byTaskId = new Map();
const unscheduled = createTaskScheduleChipButton(task);
const parent = document.createElement('div');
let parentClicks = 0;
parent.addEventListener('click', () => { parentClicks += 1; });
parent.appendChild(unscheduled);
document.body.appendChild(parent);
unscheduled.click();
out.unscheduled = {
 type: unscheduled.type,
 className: unscheduled.className,
 text: unscheduled.textContent,
 title: unscheduled.title,
 aria: unscheduled.getAttribute('aria-label'),
 parentClicks,
 createCalls: calls.create,
};
idx.byTaskId = new Map([[7, [sched]]]);
const scheduled = createTaskScheduleChipButton(task);
parent.replaceChildren(scheduled);
scheduled.click();
out.scheduled = {
 className: scheduled.className,
 text: scheduled.textContent,
 title: scheduled.title,
 aria: scheduled.getAttribute('aria-label'),
 parentClicks,
 openCalls: calls.openScheduled,
};
idx.status = 'loading';
out.loadingChipIsNull = createTaskScheduleChipButton(task) === null;
console.log(JSON.stringify(out));
"""
        harness = _build_linkedom_harness(
            self.html,
            ("computeTaskScheduleChip", "createTaskScheduleChipButton"),
            body,
            prelude=prelude,
            markup=False,
        )
        out = _run_bun_json(harness)
        uns = out["unscheduled"]
        self.assertEqual(uns["type"], "button")
        self.assertIn("task-sched-chip--unscheduled", uns["className"])
        self.assertEqual(uns["text"], "일정 미배정")
        self.assertEqual(uns["aria"], "이 업무의 일정 추가")
        self.assertEqual(uns["parentClicks"], 0)
        self.assertEqual(uns["createCalls"], [{"id": 7, "title": "chip dom task"}])
        sched = out["scheduled"]
        self.assertIn("task-sched-chip--scheduled", sched["className"])
        self.assertNotIn("is-overdue", sched["className"])
        self.assertIn("업무 일정 열기:", sched["aria"])
        self.assertEqual(sched["parentClicks"], 0)
        self.assertEqual(len(sched["openCalls"]), 1)
        self.assertEqual(sched["openCalls"][0]["id"], 44)
        self.assertTrue(out["loadingChipIsNull"])

    def test_scheduled_chip_navigation_anchors_date_and_opens_full_object(self) -> None:
        prelude = r"""
var scheduleOpen = false;
const st = { anchorDate: new Date('2026-01-01T00:00:00.000Z') };
function getScheduleState() { return st; }
const navCalls = { setMode: [], load: 0, inspector: [], replaced: [] };
function setScheduleMode(open, pushUrl) { navCalls.setMode.push([open, pushUrl]); scheduleOpen = open; }
async function loadSchedules() { navCalls.load += 1; }
function openScheduleInspector(item, trigger) { navCalls.inspector.push({ id: item.id, title: item.title, triggerIsButton: trigger && trigger.tagName === 'BUTTON' }); }
const location = { pathname: '/dashboard', search: '', hash: '' };
const history = { replaceState: (_a, _b, url) => { navCalls.replaced.push(url); location.hash = url.includes('#') ? url.slice(url.indexOf('#')) : ''; } };
"""
        body = r"""
const item = { id: 88, title: 'off-window schedule', scheduled_at: '2027-03-04T15:30:00.000Z', duration_min: 60, task_id: 7 };
const btn = document.createElement('button');
openTaskScheduleFromChip(item, btn);
const first = {
 anchor: st.anchorDate.toISOString(),
 setMode: navCalls.setMode.map(row => row.slice()),
 load: navCalls.load,
 inspector: navCalls.inspector.slice(),
 hash: location.hash,
 replaced: navCalls.replaced,
};
navCalls.setMode.length = 0;
navCalls.inspector.length = 0;
scheduleOpen = true;
openTaskScheduleFromChip(item, btn);
console.log(JSON.stringify({ first, second: { load: navCalls.load, inspector: navCalls.inspector } }));
"""
        harness = _build_linkedom_harness(self.html, ("openTaskScheduleFromChip",), body, prelude=prelude, markup=False)
        out = _run_bun_json(harness)
        self.assertEqual(out["first"]["anchor"], item if False else "2027-03-04T15:30:00.000Z")
        self.assertEqual(out["first"]["setMode"], [[True, False]])
        self.assertEqual(out["first"]["load"], 0)
        self.assertEqual(out["first"]["inspector"], [{"id": 88, "title": "off-window schedule", "triggerIsButton": True}])
        self.assertEqual(out["first"]["hash"], "#schedule")
        self.assertTrue(out["first"]["replaced"])
        self.assertEqual(out["second"]["load"], 1)
        self.assertEqual(out["second"]["inspector"][0]["id"], 88)

    def test_open_schedule_edit_dialog_prefill_blank_bot_title_task_id_reset_and_options(self) -> None:
        mini_dom = r"""
class MiniNode {
 constructor(tag, ownerDocument) {
  this.tagName = String(tag).toUpperCase(); this.ownerDocument = ownerDocument; this.parentNode = null;
  this.childNodes = []; this.attributes = {}; this.dataset = {}; this.className = ''; this.id = '';
  this.hidden = false; this.disabled = false; this.open = false; this.textContent = ''; this.value = ''; this.type = '';
 }
 append(...nodes) { for (const node of nodes) { if (!node) continue; node.parentNode = this; this.childNodes.push(node); } }
 appendChild(node) { this.append(node); return node; }
 replaceChildren(...nodes) { this.childNodes = []; this.append(...nodes); }
 setAttribute(name, value) { this.attributes[name] = String(value); }
 getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
 addEventListener() {}
 focus() { this.ownerDocument.activeElement = this; }
 showModal() { this.open = true; }
}
class MiniDocument {
 constructor() { this.activeElement = null; this.body = this.createElement('body'); }
 createElement(tag) { return new MiniNode(tag, this); }
}
const document = new MiniDocument();
globalThis.document = document;
const elements = new Map();
function ensureEl(id, tag = 'input') { if (!elements.has(id)) { const node = document.createElement(tag); node.id = id; elements.set(id, node); } return elements.get(id); }
const $ = id => ensureEl(id);
for (const id of ['schedEditBot','schedEditTheme','schedEditTitleInput','schedEditWhy','schedEditScheduledAt','schedEditDuration','schedEditStatus','schedEditDeferReason','schedEditDetails']) ensureEl(id);
for (const id of ['schedEditTitle','schedEditError','schedEditDeferField']) ensureEl(id, 'div');
ensureEl('schedEditForm', 'form');
ensureEl('schedThemeSuggestions', 'datalist');
ensureEl('scheduleEditDialog', 'dialog');
"""
        prelude = mini_dom + r"""
const t = (ko, en) => ko;
function botPeers() { return [{ id: 'botA', alias: 'Alpha', role: 'bot' }, { id: 'botB', alias: 'Beta', role: 'bot' }]; }
function peerLabel(peer) { return peer.alias || peer.name || peer.id; }
function online() { return true; }
var _scheduleStateStore = null;
"""
        names = ("getScheduleState", "toDatetimeLocalString", "populateScheduleEditOptions", "syncScheduleEditDeferField", "openScheduleEditDialog")
        body = r"""
const out = {};
openScheduleEditDialog(null, { task_id: 42, bot_id: '', title: 'Task linked title', theme: '', why: '' });
out.prefill = {
 options: $('schedEditBot').childNodes.map(o => o.value),
 selected: $('schedEditBot').value,
 titleInput: $('schedEditTitleInput').value,
 heading: $('schedEditTitle').textContent,
 taskId: $('schedEditForm').dataset.taskId || null,
 open: $('scheduleEditDialog').open,
 stateBots: getScheduleState().bots.map(b => b.id),
};
openScheduleEditDialog(null, { bot_id: 'botB', title: 'explicit bot' });
out.explicitBot = { selected: $('schedEditBot').value, taskId: $('schedEditForm').dataset.taskId || null };
openScheduleEditDialog(null);
out.resetOpen = { taskId: $('schedEditForm').dataset.taskId || null, titleInput: $('schedEditTitleInput').value, selected: $('schedEditBot').value };
openScheduleEditDialog({ id: 9, bot_id: 'botA', theme: 'ops', title: 'existing', why: 'why', scheduled_at: '2027-01-15T06:00:00.000Z', duration_min: 30, status: 'pending' });
out.existing = { taskId: $('schedEditForm').dataset.taskId || null, selected: $('schedEditBot').value, titleInput: $('schedEditTitleInput').value, editingId: getScheduleState().editingId };
console.log(JSON.stringify(out));
"""
        parts = [prelude]
        for name in names:
            parts.append(_extract_top_level_function(self.html, name))
        parts.append(body)
        out = _run_bun_json("\n\n".join(parts))
        self.assertEqual(out["prefill"]["options"], ["", "botA", "botB"])
        self.assertEqual(out["prefill"]["selected"], "")
        self.assertEqual(out["prefill"]["titleInput"], "Task linked title")
        self.assertEqual(out["prefill"]["heading"], "일정 추가")
        self.assertEqual(out["prefill"]["taskId"], "42")
        self.assertTrue(out["prefill"]["open"])
        self.assertEqual(out["prefill"]["stateBots"], ["botA", "botB"])
        self.assertEqual(out["explicitBot"]["selected"], "botB")
        self.assertIsNone(out["explicitBot"]["taskId"])
        self.assertIsNone(out["resetOpen"]["taskId"])
        self.assertIsNone(out["existing"]["taskId"])
        self.assertEqual(out["existing"]["selected"], "botA")
        self.assertEqual(out["existing"]["titleInput"], "existing")
        self.assertEqual(out["existing"]["editingId"], "9")

    def test_validate_schedule_draft_carries_task_id_for_real_post_body(self) -> None:
        fn = _extract_top_level_function(self.html, "validateScheduleDraft")
        body = f"""
{fn}
const check = validateScheduleDraft({{
 bot_id: 'botA', theme: 'ops', title: 'task linked', why: 'needed', scheduled_at: '2027-01-15T06:00:00Z',
 duration_min: '60', status: 'pending', details: '', defer_reason: '', task_id: '42',
}}, [{{ id: 'botA' }}]);
console.log(JSON.stringify({{ ok: check.ok, task_id: check.normalized.task_id, serialized: JSON.stringify(check.normalized).includes('"task_id":"42"') }}));
"""
        out = _run_bun_json(body)
        self.assertTrue(out["ok"])
        self.assertEqual(out["task_id"], "42")
        self.assertTrue(out["serialized"])


class LoadSchedulesBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _harness(self) -> str:
        names = (
            "getScheduleState",
            "getTaskScheduleIndexState",
            "scheduleTzParts",
            "scheduleTzWallToUtcMs",
            "scheduleQueryWindow",
            "loadSchedules",
        )
        prelude = r"""
var _scheduleStateStore = null;
var scheduleOpen = false;
const t = (ko, en) => ko;
function updateSchedulePendingBadge() {}
function renderScheduleView() {}
function showToast() {}
function $(id) { return null; }
function setScheduleScrollLeft() {}
function updateScheduleRangeLabelFromScroll() {}
function autoScrollScheduleDayView() {}
"""
        body = r"""
const calls = [];
let queue = [];
let pending = [];
async function api(path) {
 calls.push(path);
 if (queue.length) return queue.shift();
 return await new Promise(resolve => pending.push(resolve));
}
const st0 = getScheduleState();
st0.anchorDate = new Date('2027-01-15T12:00:00.000Z');
st0.timezone = 'Asia/Seoul';
const row1 = { id: 1, bot_id: 'b', scheduled_at: '2027-01-15T01:00:00.000Z', duration_min: 60, status: 'pending' };
const row2 = { id: 2, bot_id: 'b', scheduled_at: '2027-01-15T02:00:00.000Z', duration_min: 60, status: 'pending' };
queue = [
 { ok: true, timezone: 'Asia/Seoul', schedules: [row1], bots: [{ id: 'b' }], counts: { total: 2, pending: 2 }, themes: ['ops'], has_more: true, next_cursor: { after_scheduled_at: row1.scheduled_at, after_id: 1 } },
 { ok: true, timezone: 'Asia/Seoul', schedules: [row2], bots: [{ id: 'b' }], counts: { total: 2, pending: 2 }, themes: ['ops'], has_more: false, next_cursor: null },
];
await loadSchedules();
const success = {
 calls: calls.slice(),
 ids: getScheduleState().schedules.map(row => row.id),
 isComplete: getScheduleState().isComplete,
 counts: getScheduleState().counts,
 themes: getScheduleState().themes,
 taskIndexStatus: getTaskScheduleIndexState().status,
 taskIndexSize: getTaskScheduleIndexState().byTaskId.size,
};
// Partial failure keeps the window incomplete rather than presenting a false free/empty load.
_scheduleStateStore = null;
calls.length = 0;
pending = [];
const st1 = getScheduleState();
st1.anchorDate = new Date('2027-01-15T12:00:00.000Z');
st1.timezone = 'Asia/Seoul';
queue = [
 { ok: true, schedules: [row1], bots: [], counts: { total: 2 }, themes: [], has_more: true, next_cursor: { after_scheduled_at: row1.scheduled_at, after_id: 1 } },
 Promise.reject(new Error('page two failed')),
];
await loadSchedules();
const partial = { isComplete: getScheduleState().isComplete, rows: getScheduleState().schedules.length, calls: calls.length };
// Stale generation is discarded: first response resolves after a newer load began.
_scheduleStateStore = null;
calls.length = 0;
pending = [];
queue = [];
const st2 = getScheduleState();
st2.anchorDate = new Date('2027-01-15T12:00:00.000Z');
st2.timezone = 'Asia/Seoul';
const pOld = loadSchedules();
const pNew = loadSchedules();
pending[0]({ ok: true, schedules: [{ id: 101 }], bots: [], counts: { total: 1 }, themes: [], has_more: false, next_cursor: null });
await pOld;
pending[1]({ ok: true, schedules: [{ id: 202 }], bots: [], counts: { total: 1 }, themes: [], has_more: false, next_cursor: null });
await pNew;
const stale = { ids: getScheduleState().schedules.map(row => row.id), isComplete: getScheduleState().isComplete, calls: calls.length };
_scheduleStateStore = null;
calls.length = 0;
pending = [];
queue = [
 { ok: true, timezone: 'Asia/Seoul', schedules: [], bots: [], counts: { total: 0, pending: 0 }, themes: [], next_cursor: null },
];
const stMissing = getScheduleState();
stMissing.anchorDate = new Date('2027-01-15T12:00:00.000Z');
stMissing.timezone = 'Asia/Seoul';
await loadSchedules();
const missingHasMore = { isComplete: getScheduleState().isComplete, rows: getScheduleState().schedules.length, calls: calls.length };
_scheduleStateStore = null;
calls.length = 0;
pending = [];
queue = [
 { ok: true, timezone: 'Asia/Seoul', schedules: [], bots: [], counts: { total: 2, pending: 2 }, themes: [], has_more: false, next_cursor: null },
];
const stMismatch = getScheduleState();
stMismatch.anchorDate = new Date('2027-01-15T12:00:00.000Z');
stMismatch.timezone = 'Asia/Seoul';
await loadSchedules();
const countMismatch = { isComplete: getScheduleState().isComplete, rows: getScheduleState().schedules.length, calls: calls.length };
_scheduleStateStore = null;
calls.length = 0;
pending = [];
const tzRow = { id: 77, bot_id: 'b', scheduled_at: '2027-01-16T20:00:00.000Z', duration_min: 60, status: 'pending' };
queue = [
 { ok: true, timezone: 'UTC', schedules: [], bots: [{ id: 'b' }], counts: { total: 0, pending: 0 }, themes: [], has_more: false, next_cursor: null },
 { ok: true, timezone: 'UTC', schedules: [tzRow], bots: [{ id: 'b' }], counts: { total: 1, pending: 1 }, themes: [], has_more: false, next_cursor: null },
];
const stTz = getScheduleState();
stTz.anchorDate = new Date('2027-01-15T12:00:00.000Z');
stTz.timezone = 'Asia/Seoul';
await loadSchedules();
const qp0 = new URLSearchParams(calls[0].split('?')[1]);
const qp1 = new URLSearchParams(calls[1].split('?')[1]);
const tzRedrain = {
 calls: calls.length,
 firstFrom: qp0.get('from'),
 firstTo: qp0.get('to'),
 secondFrom: qp1.get('from'),
 secondTo: qp1.get('to'),
 ids: getScheduleState().schedules.map(row => row.id),
 timezone: getScheduleState().timezone,
 isComplete: getScheduleState().isComplete,
};
_scheduleStateStore = null;
calls.length = 0;
pending = [];
const page500 = Array.from({ length: 500 }, (_, i) => ({ id: i + 1, bot_id: 'b', status: 'pending', scheduled_at: '2027-01-15T03:00:00.000Z', duration_min: 60 }));
const row501 = { id: 501, bot_id: 'b', status: 'pending', scheduled_at: '2027-01-15T04:00:00.000Z', duration_min: 60 };
const movedRow1 = { id: 1, bot_id: 'b', status: 'pending', scheduled_at: '2027-01-15T04:00:00.000Z', duration_min: 60 };
queue = [
 { ok: true, timezone: 'Asia/Seoul', schedules: page500, bots: [{ id: 'b' }], counts: { total: 501, pending: 501 }, themes: [], has_more: true, next_cursor: { after_scheduled_at: '2027-01-15T03:00:00.000Z', after_id: 500 } },
 { ok: true, timezone: 'Asia/Seoul', schedules: [row501, movedRow1], bots: [{ id: 'b' }], counts: { total: 501, pending: 501 }, themes: [], has_more: false, next_cursor: null },
];
const stDup = getScheduleState();
stDup.anchorDate = new Date('2027-01-15T12:00:00.000Z');
stDup.timezone = 'Asia/Seoul';
await loadSchedules();
const duplicateMove = { isComplete: getScheduleState().isComplete, rows: getScheduleState().schedules.length, calls: calls.length };
_scheduleStateStore = null;
calls.length = 0;
pending = [];
queue = [
 { ok: true, timezone: 'Asia/Seoul', schedules: page500, bots: [{ id: 'b' }], counts: { total: 501, pending: 501 }, themes: [], has_more: true, next_cursor: { after_scheduled_at: '2027-01-15T03:00:00.000Z', after_id: 500 } },
 { ok: true, timezone: 'Asia/Seoul', schedules: [row501], bots: [{ id: 'b' }], counts: { total: 502, pending: 502 }, themes: [], has_more: false, next_cursor: null },
];
const stDrift = getScheduleState();
stDrift.anchorDate = new Date('2027-01-15T12:00:00.000Z');
stDrift.timezone = 'Asia/Seoul';
await loadSchedules();
const countDrift = { isComplete: getScheduleState().isComplete, rows: getScheduleState().schedules.length, calls: calls.length };
console.log(JSON.stringify({ success, partial, stale, missingHasMore, countMismatch, tzRedrain, duplicateMove, countDrift }));
"""
        parts = [prelude]
        for name in names:
            parts.append(_extract_top_level_function(self.html, name))
        parts.append(body)
        return "\n\n".join(parts)

    def test_window_loader_drains_opt_in_pages_and_never_uses_partial_or_stale_rows(self) -> None:
        out = _run_bun_json(self._harness())
        success = out["success"]
        self.assertEqual(success["ids"], [1, 2])
        self.assertTrue(success["isComplete"])
        self.assertEqual(success["counts"], {"total": 2, "pending": 2})
        self.assertEqual(success["themes"], ["ops"])
        self.assertEqual(success["taskIndexStatus"], "idle")
        self.assertEqual(success["taskIndexSize"], 0)
        self.assertEqual(len(success["calls"]), 2)
        for url in success["calls"]:
            self.assertIn("paginate=1", url)
            self.assertIn("limit=500", url)
            self.assertIn("from=", url)
            self.assertIn("to=", url)
        self.assertIn("after_scheduled_at=", success["calls"][1])
        self.assertIn("after_id=1", success["calls"][1])
        self.assertEqual(out["partial"], {"isComplete": False, "rows": 0, "calls": 2})
        self.assertEqual(out["stale"], {"ids": [202], "isComplete": True, "calls": 2})
        self.assertEqual(out["missingHasMore"], {"isComplete": False, "rows": 0, "calls": 1})
        self.assertEqual(out["countMismatch"], {"isComplete": False, "rows": 0, "calls": 1})
        tz = out["tzRedrain"]
        self.assertEqual(tz["calls"], 2)
        self.assertEqual(tz["firstFrom"], "2027-01-13T15:00:00.000Z")
        self.assertEqual(tz["firstTo"], "2027-01-16T15:00:00.000Z")
        self.assertEqual(tz["secondFrom"], "2027-01-14T00:00:00.000Z")
        self.assertEqual(tz["secondTo"], "2027-01-17T00:00:00.000Z")
        self.assertEqual(tz["ids"], [77])
        self.assertEqual(tz["timezone"], "UTC")
        self.assertTrue(tz["isComplete"])
        self.assertEqual(out["duplicateMove"], {"isComplete": False, "rows": 0, "calls": 2})
        self.assertEqual(out["countDrift"], {"isComplete": False, "rows": 0, "calls": 2})

    def test_zero_total_snapshot_supersedes_in_flight_stale_window_response(self) -> None:
        names = (
            "getScheduleState",
            "getTaskScheduleIndexState",
            "scheduleTzParts",
            "scheduleTzWallToUtcMs",
            "scheduleQueryWindow",
            "loadSchedules",
            "onScheduleSnapshotUpdate",
        )
        prelude = r"""
var _scheduleStateStore = null;
var scheduleOpen = true;
const t = (ko, en) => ko;
function updateSchedulePendingBadge() {}
function renderScheduleView() {}
function showToast() {}
function syncTaskScheduleIndex() {}
function $(id) { return null; }
function setScheduleScrollLeft() {}
function updateScheduleRangeLabelFromScroll() {}
function autoScrollScheduleDayView() {}
function requestAnimationFrame() {}
"""
        body = r"""
const calls = [];
const pending = [];
async function api(path) {
 calls.push(path);
 return await new Promise(resolve => pending.push(resolve));
}
const st = getScheduleState();
st.anchorDate = new Date('2027-01-15T12:00:00.000Z');
st.timezone = 'Asia/Seoul';
const staleRow = { id: 55, bot_id: 'b', scheduled_at: '2027-01-15T01:00:00.000Z', duration_min: 60, status: 'pending' };
const zeroSummary = { total: 0, pending: 0, done: 0, hold: 0, deferred: 0, updated_at: 'zero-1' };
const pOld = loadSchedules();
onScheduleSnapshotUpdate({ schedules_summary: zeroSummary });
const callsAfterSnapshot = calls.length;
pending[0]({ ok: true, timezone: 'Asia/Seoul', schedules: [staleRow], bots: [{ id: 'b' }], counts: { total: 1, pending: 1 }, themes: [], has_more: false, next_cursor: null });
await pOld;
onScheduleSnapshotUpdate({ schedules_summary: zeroSummary });
const callsAfterRepeat = calls.length;
pending[1]({ ok: true, timezone: 'Asia/Seoul', schedules: [], bots: [{ id: 'b' }], counts: { total: 0, pending: 0 }, themes: [], has_more: false, next_cursor: null });
await new Promise(resolve => setTimeout(resolve, 10));
console.log(JSON.stringify({
 callsAfterSnapshot,
 callsAfterRepeat,
 calls: calls.length,
 ids: getScheduleState().schedules.map(row => row.id),
 isComplete: getScheduleState().isComplete,
 counts: getScheduleState().counts,
}));
"""
        parts = [prelude]
        for name in names:
            parts.append(_extract_top_level_function(self.html, name))
        parts.append(body)
        out = _run_bun_json("\n\n".join(parts))
        self.assertEqual(out["callsAfterSnapshot"], 2)
        self.assertEqual(out["callsAfterRepeat"], 2)
        self.assertEqual(out["calls"], 2)
        self.assertEqual(out["ids"], [])
        self.assertTrue(out["isComplete"])
        self.assertEqual(out["counts"]["total"], 0)


class RenderedLoadDomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _render_harness(self, body: str) -> str:
        prelude = "let currentLang = 'ko';\nconst t = (ko, en) => (currentLang === 'en' ? en : ko);"
        names = (
            "packScheduleLanes",
            "computeBotScheduleLoad",
            "formatScheduleDisplayTitle",
            "buildScheduleCardElement",
            "renderScheduleTimelineGrid",
            "renderScheduleAgendaList",
        )
        return _build_linkedom_harness(self.html, names, body, prelude=prelude, markup=True)

    def test_timeline_second_row_load_labels_overlap_and_height_sync_ko_en_incomplete(self) -> None:
        body = r"""
function samplePayload() {
 return {
  timezone: 'Asia/Seoul',
  bots: [{ id: 'alpha', alias: 'Alpha Bot', status: 'online', role: 'bot' }],
  schedules: [
   { id: 1, bot_id: 'alpha', theme: 'ops', title: 'overlap one', scheduled_at: '2027-01-15T01:00:00.000Z', duration_min: 120, status: 'pending' },
   { id: 2, bot_id: 'alpha', theme: 'ops', title: 'overlap two', scheduled_at: '2027-01-15T01:30:00.000Z', duration_min: 90, status: 'hold' },
   { id: 3, bot_id: 'alpha', theme: 'ops', title: 'done item', scheduled_at: '2027-01-15T03:00:00.000Z', duration_min: 30, status: 'done' },
  ],
 };
}
function renderLoad(lang, complete) {
 currentLang = lang;
 const target = document.getElementById('scheduleSpace');
 const meta = renderScheduleTimelineGrid(target, samplePayload(), {
  viewMode: 'day', anchorDate: '2027-01-15T12:00:00.000Z', nowMs: Date.parse('2027-01-15T12:00:00.000Z'), selectedId: null,
  activeBotsOnly: false, tz: 'Asia/Seoul', isComplete: complete,
 }, {});
 const rail = document.querySelector('.sched-bot-row[data-bot-id="alpha"]');
 const grid = document.querySelector('.sched-grid-row[data-bot-id="alpha"]');
 const load = rail && rail.querySelector('.sched-bot-load');
 return {
  renderedCards: meta.renderedCards,
  railHeight: rail && rail.style.height,
  gridHeight: grid && grid.style.height,
  loadText: load && load.textContent,
  loadClass: load && load.className,
  overlap: load && Boolean(load.querySelector('.sched-bot-overlap-pill')),
  title: load && load.title,
  aria: load && load.getAttribute('aria-label'),
  loadOrder: rail ? Array.from(rail.childNodes).indexOf(load) : -1,
 };
}
console.log(JSON.stringify({
 ko: renderLoad('ko', true),
 en: renderLoad('en', true),
 incompleteKo: renderLoad('ko', false),
 incompleteEn: renderLoad('en', false),
}));
"""
        out = _run_bun_json(self._render_harness(body))
        ko = out["ko"]
        self.assertGreater(ko["renderedCards"], 0)
        self.assertEqual(ko["railHeight"], ko["gridHeight"])
        self.assertIn("예약", ko["loadText"])
        self.assertIn("완료", ko["loadText"])
        self.assertTrue(ko["overlap"])
        self.assertIn("중복", ko["loadText"])
        self.assertIn("충돌 쌍", ko["title"])
        self.assertEqual(ko["title"], ko["aria"])
        self.assertEqual(ko["loadClass"], "sched-bot-load")
        self.assertEqual(ko["loadOrder"], 3)
        en = out["en"]
        self.assertIn("Plan", en["loadText"])
        self.assertIn("Done", en["loadText"])
        self.assertIn("Overlap", en["loadText"])
        for key in ("incompleteKo", "incompleteEn"):
            self.assertIn("확인 중" if key.endswith("Ko") else "Checking", out[key]["loadText"])
            self.assertNotIn("여유", out[key]["loadText"])
            self.assertNotIn("Free", out[key]["loadText"])
            self.assertFalse(out[key]["overlap"])

    def test_agenda_strip_position_empty_state_and_ko_en_incomplete(self) -> None:
        body = r"""
function payload(rows) {
 return {
  timezone: 'Asia/Seoul',
  bots: [{ id: 'alpha', alias: 'Alpha Bot', status: 'online' }, { id: 'beta', alias: 'Beta Bot', status: 'offline' }],
  schedules: rows,
 };
}
const rows = [
 { id: 1, bot_id: 'alpha', theme: 'ops', title: 'alpha overlap one', scheduled_at: '2027-01-15T01:00:00.000Z', duration_min: 90, status: 'pending' },
 { id: 2, bot_id: 'alpha', theme: 'ops', title: 'alpha overlap two', scheduled_at: '2027-01-15T01:30:00.000Z', duration_min: 90, status: 'pending' },
 { id: 3, bot_id: 'beta', theme: 'ops', title: 'beta plan', scheduled_at: '2027-01-15T02:00:00.000Z', duration_min: 30, status: 'done' },
];
function renderAgenda(lang, complete, rowsIn) {
 currentLang = lang;
 const agenda = document.getElementById('schedAgendaView');
 const meta = renderScheduleAgendaList(agenda, payload(rowsIn), {
  anchorDate: '2027-01-15T12:00:00.000Z', nowMs: Date.parse('2027-01-15T12:00:00.000Z'), tz: 'Asia/Seoul', isComplete: complete,
 }, {});
 const first = agenda.childNodes[0];
 const strip = agenda.querySelector('.sched-agenda-load-strip');
 return {
  firstClass: first && first.className,
  stripExists: Boolean(strip),
  stripBeforeGroup: Boolean(strip && agenda.childNodes[1] && String(agenda.childNodes[1].className).includes('sched-agenda-day')),
  text: strip ? strip.textContent : '',
  items: strip ? strip.querySelectorAll('.sched-agenda-load-item').length : 0,
  overlapPills: strip ? strip.querySelectorAll('.sched-bot-overlap-pill').length : 0,
  renderedCards: meta.renderedCards,
 };
}
console.log(JSON.stringify({
 ko: renderAgenda('ko', true, rows),
 en: renderAgenda('en', true, rows),
 incompleteKo: renderAgenda('ko', false, rows),
 incompleteEn: renderAgenda('en', false, rows),
 empty: renderAgenda('ko', true, []),
}));
"""
        out = _run_bun_json(self._render_harness(body))
        for key in ("ko", "en"):
            result = out[key]
            self.assertEqual(result["firstClass"], "sched-agenda-load-strip")
            self.assertTrue(result["stripExists"])
            self.assertTrue(result["stripBeforeGroup"])
            self.assertEqual(result["items"], 2)
            self.assertEqual(result["overlapPills"], 1)
            self.assertEqual(result["renderedCards"], 3)
        self.assertIn("예약", out["ko"]["text"])
        self.assertIn("중복", out["ko"]["text"])
        self.assertIn("Plan", out["en"]["text"])
        self.assertIn("Overlap", out["en"]["text"])
        self.assertIn("확인 중", out["incompleteKo"]["text"])
        self.assertIn("Checking", out["incompleteEn"]["text"])
        self.assertNotIn("여유", out["incompleteKo"]["text"])
        self.assertNotIn("Free", out["incompleteEn"]["text"])
        self.assertNotEqual(out["empty"]["firstClass"], "sched-agenda-load-strip")
        self.assertFalse(out["empty"]["stripExists"])
        self.assertEqual(out["empty"]["renderedCards"], 0)

    def test_status_chip_click_reloads_filtered_window_and_discards_stale_pages(self) -> None:
        names = (
            "getScheduleState",
            "scheduleTzParts",
            "scheduleTzWallToUtcMs",
            "scheduleQueryWindow",
            "packScheduleLanes",
            "filterScheduleItems",
            "computeBotScheduleLoad",
            "formatScheduleDisplayTitle",
            "buildScheduleCardElement",
            "renderScheduleTimelineGrid",
            "renderScheduleAgendaList",
            "updateScheduleActiveBotsToggle",
            "renderScheduleView",
            "loadSchedules",
            "wireScheduleDashboard",
        )
        prelude = r"""
var _scheduleStateStore = null;
var scheduleOpen = true;
var boardOpen = false;
let schedulePointerGesture = null;
let scheduleRenderDeferred = false;
const cancelSchedulePointerGesture = () => {};
const t = (ko, en) => en;
function updateSchedulePendingBadge() {}
function updateScheduleToolbarUi() {}
function showToast() {}
function $(id) { return document.getElementById(id); }
function setScheduleScrollLeft() {}
function updateScheduleRangeLabelFromScroll() {}
function autoScrollScheduleDayView() {}
function requestAnimationFrame() {}
function openScheduleInspector() {}
function openScheduleEditDialog() {}
function openHubBotWithSchedulePrompt() {}
function wireScheduleMobileFilterToggle() { return null; }
function syncScheduleEditDeferField() {}
function createSchedulePanHandler() { return { isClickSuppressed: () => false, isDragging: () => false }; }
function maybeShiftScheduleEdge() {}
function setScheduleMode() {}
function closeScheduleInspector() {}
"""
        body = r"""
const calls = [];
let mode = 'simple';
const deferred = [];
const bots = [
 { id: 'pendingBot', alias: 'Pending Bot', status: 'online', role: 'bot' },
 { id: 'doneBot', alias: 'Done Bot', status: 'online', role: 'bot' },
];
const pendingRow = { id: 1, bot_id: 'pendingBot', theme: 'ops', title: 'pending item', scheduled_at: '2027-01-15T01:00:00.000Z', duration_min: 60, status: 'pending' };
const doneRow = { id: 2, bot_id: 'doneBot', theme: 'ops', title: 'done item', scheduled_at: '2027-01-15T01:00:00.000Z', duration_min: 60, status: 'done' };
const stalePendingRow = { id: 3, bot_id: 'pendingBot', theme: 'ops', title: 'stale pending page', scheduled_at: '2027-01-15T02:00:00.000Z', duration_min: 30, status: 'pending' };
function payloadFor(status) {
 const rows = status === 'pending' ? [pendingRow] : status === 'done' ? [doneRow] : [pendingRow, doneRow];
 return {
  ok: true,
  timezone: 'Asia/Seoul',
  schedules: rows,
  bots,
  counts: { total: 2, pending: 1, done: 1, hold: 0, deferred: 0 },
  themes: ['ops'],
  has_more: false,
  next_cursor: null,
 };
}
async function api(path) {
 calls.push(path);
 const qp = new URLSearchParams(path.slice(path.indexOf('?') + 1));
 const status = qp.get('status') || 'all';
 if (mode === 'hold-pending' && status === 'pending') {
  if (!qp.get('after_id')) {
   return {
    ...payloadFor('pending'),
    schedules: [pendingRow],
    counts: { total: 3, pending: 2, done: 1, hold: 0, deferred: 0 },
    has_more: true,
    next_cursor: { after_scheduled_at: pendingRow.scheduled_at, after_id: 1 },
   };
  }
  return await new Promise(resolve => deferred.push(resolve));
 }
 return payloadFor(status);
}
async function flush() {
 for (let i = 0; i < 40; i += 1) await Promise.resolve();
}
function chip(status) {
 return document.querySelector('.sched-filter-chip[data-sched-status-filter="' + status + '"]');
}
function statusesInDom() {
 return Array.from(document.querySelectorAll('.sched-card')).map(el => el.getAttribute('data-schedule-status')).sort();
}
function idsInState() {
 return getScheduleState().schedules.map(row => row.id).sort((a, b) => a - b);
}
function loadText(botId) {
 const row = document.querySelector('.sched-bot-row[data-bot-id="' + botId + '"]');
 const text = row && row.querySelector('.sched-bot-load-text');
 return text ? text.textContent : '';
}
function resetWindowState() {
 const st = getScheduleState();
 st.statusFilter = 'all';
 st.schedules = [];
 st.bots = [];
 st.counts = { total: 0, pending: 0, done: 0, hold: 0, deferred: 0 };
 st.themes = [];
 st.isComplete = false;
 st.loading = false;
}
const st = getScheduleState();
st.anchorDate = new Date('2027-01-15T12:00:00.000Z');
st.timezone = 'Asia/Seoul';
st.viewMode = 'day';
st.activeBotsOnly = false;
wireScheduleDashboard();
const out = {};

chip('pending').click();
await flush();
await loadSchedules({ silent: true });
const pendingSilentStatuses = calls.map(path => (new URLSearchParams(path.slice(path.indexOf('?') + 1))).get('status') || 'all');
const idsBeforeAllSwitch = idsInState();
const callsBeforeAll = calls.length;
chip('all').click();
await flush();
const allStatuses = calls.map(path => (new URLSearchParams(path.slice(path.indexOf('?') + 1))).get('status') || 'all');
out.pendingToAll = {
 beforeSwitchIds: idsBeforeAllSwitch,
 callsBeforeAll,
 allCalls: allStatuses.length,
 allRequestStatuses: allStatuses,
 pendingRequestStatuses: pendingSilentStatuses,
 ids: idsInState(),
 domStatuses: statusesInDom(),
 isComplete: getScheduleState().isComplete,
 doneLoad: loadText('doneBot'),
};

resetWindowState();
chip('pending').click();
await flush();
await loadSchedules({ silent: true });
chip('done').click();
await flush();
out.pendingToDone = {
 ids: idsInState(),
 domStatuses: statusesInDom(),
 isComplete: getScheduleState().isComplete,
 lastStatus: (new URLSearchParams(calls[calls.length - 1].slice(calls[calls.length - 1].indexOf('?') + 1))).get('status') || 'all',
};

resetWindowState();
mode = 'hold-pending';
const callsBeforeMid = calls.length;
chip('pending').click();
await flush();
const heldPendingCalls = calls.length - callsBeforeMid;
chip('all').click();
await flush();
const idsBeforeStaleResolve = idsInState();
const staleResolve = deferred.shift();
if (staleResolve) {
 staleResolve({
  ...payloadFor('pending'),
  schedules: [stalePendingRow],
  counts: { total: 3, pending: 2, done: 1, hold: 0, deferred: 0 },
  has_more: false,
  next_cursor: null,
 });
}
await flush();
mode = 'simple';
out.midPagingSwitch = {
 heldPendingCalls,
 totalCalls: calls.length - callsBeforeMid,
 requestStatuses: calls.slice(callsBeforeMid).map(path => (new URLSearchParams(path.slice(path.indexOf('?') + 1))).get('status') || 'all'),
 idsBeforeStaleResolve,
 idsAfterStaleResolve: idsInState(),
 domStatuses: statusesInDom(),
 isComplete: getScheduleState().isComplete,
 staleDeferredSeen: staleResolve ? 1 : 0,
};
console.log(JSON.stringify(out));
"""
        out = _run_bun_json(_build_linkedom_harness(self.html, names, body, prelude=prelude, markup=True), timeout=40)
        all_switch = out["pendingToAll"]
        self.assertEqual(all_switch["pendingRequestStatuses"], ["pending", "pending"])
        self.assertEqual(all_switch["beforeSwitchIds"], [1])
        self.assertGreater(all_switch["allCalls"], all_switch["callsBeforeAll"])
        self.assertEqual(all_switch["allRequestStatuses"][-1], "all")
        self.assertEqual(all_switch["ids"], [1, 2])
        self.assertEqual(all_switch["domStatuses"], ["done", "pending"])
        self.assertTrue(all_switch["isComplete"])
        self.assertIn("Done 1h", all_switch["doneLoad"])
        self.assertNotEqual(all_switch["doneLoad"], "Free")

        done_switch = out["pendingToDone"]
        self.assertEqual(done_switch["ids"], [2])
        self.assertEqual(done_switch["domStatuses"], ["done"])
        self.assertEqual(done_switch["lastStatus"], "done")
        self.assertTrue(done_switch["isComplete"])

        mid = out["midPagingSwitch"]
        self.assertEqual(mid["heldPendingCalls"], 2)
        self.assertEqual(mid["totalCalls"], 3)
        self.assertEqual(mid["requestStatuses"], ["pending", "pending", "all"])
        self.assertEqual(mid["idsBeforeStaleResolve"], [1, 2])
        self.assertEqual(mid["idsAfterStaleResolve"], [1, 2])
        self.assertEqual(mid["domStatuses"], ["done", "pending"])
        self.assertTrue(mid["isComplete"])
        self.assertEqual(mid["staleDeferredSeen"], 1)

    def test_retried_timezone_mismatch_fails_incomplete_without_free_badge(self) -> None:
        names = (
            "getScheduleState",
            "scheduleTzParts",
            "scheduleTzWallToUtcMs",
            "scheduleQueryWindow",
            "packScheduleLanes",
            "filterScheduleItems",
            "computeBotScheduleLoad",
            "formatScheduleDisplayTitle",
            "buildScheduleCardElement",
            "renderScheduleTimelineGrid",
            "renderScheduleAgendaList",
            "updateScheduleActiveBotsToggle",
            "renderScheduleView",
            "loadSchedules",
        )
        prelude = r"""
var _scheduleStateStore = null;
var scheduleOpen = true;
let schedulePointerGesture = null;
let scheduleRenderDeferred = false;
const cancelSchedulePointerGesture = () => {};
const t = (ko, en) => en;
function updateSchedulePendingBadge() {}
function updateScheduleToolbarUi() {}
function showToast() {}
function $(id) { return document.getElementById(id); }
function setScheduleScrollLeft() {}
function updateScheduleRangeLabelFromScroll() {}
function autoScrollScheduleDayView() {}
function requestAnimationFrame() {}
function openScheduleInspector() {}
function openScheduleEditDialog() {}
function openHubBotWithSchedulePrompt() {}
"""
        body = r"""
const calls = [];
let queue = [];
async function api(path) {
 calls.push(path);
 return queue.shift();
}
const st = getScheduleState();
st.anchorDate = new Date('2027-01-15T12:00:00.000Z');
st.timezone = 'Asia/Seoul';
st.viewMode = 'day';
st.activeBotsOnly = false;
const bots = [{ id: 'alpha', alias: 'Alpha Bot', status: 'online', role: 'bot' }];
queue = [
 { ok: true, timezone: 'Asia/Seoul', schedules: [], bots, counts: { total: 0, pending: 0, done: 0 }, themes: [], has_more: false, next_cursor: null },
];
await loadSchedules();
const initialTextEl = document.querySelector('.sched-bot-load-text');
queue = [
 { ok: true, timezone: 'UTC', schedules: [], bots, counts: { total: 0, pending: 0, done: 0 }, themes: [], has_more: false, next_cursor: null },
 { ok: true, timezone: 'America/Los_Angeles', schedules: [], bots, counts: { total: 0, pending: 0, done: 0 }, themes: [], has_more: false, next_cursor: null },
];
await loadSchedules();
const failedTextEl = document.querySelector('.sched-bot-load-text');
const qp1 = new URLSearchParams(calls[1].split('?')[1]);
const qp2 = new URLSearchParams(calls[2].split('?')[1]);
console.log(JSON.stringify({
 initialText: initialTextEl && initialTextEl.textContent,
 failedText: failedTextEl && failedTextEl.textContent,
 isComplete: getScheduleState().isComplete,
 rows: getScheduleState().schedules.length,
 calls: calls.length,
 firstRetryFrom: qp1.get('from'),
 firstRetryTo: qp1.get('to'),
 retriedFrom: qp2.get('from'),
 retriedTo: qp2.get('to'),
}));
"""
        out = _run_bun_json(_build_linkedom_harness(self.html, names, body, prelude=prelude, markup=True))
        self.assertEqual(out["initialText"], "Free")
        self.assertEqual(out["failedText"], "Checking…")
        self.assertNotIn("Free", out["failedText"])
        self.assertFalse(out["isComplete"])
        self.assertEqual(out["rows"], 0)
        self.assertEqual(out["calls"], 3)
        self.assertEqual(out["firstRetryFrom"], "2027-01-13T15:00:00.000Z")
        self.assertEqual(out["firstRetryTo"], "2027-01-16T15:00:00.000Z")
        self.assertEqual(out["retriedFrom"], "2027-01-14T00:00:00.000Z")
        self.assertEqual(out["retriedTo"], "2027-01-17T00:00:00.000Z")

    def test_populated_timeline_removes_free_badge_when_refresh_fails(self) -> None:
        names = (
            "getScheduleState",
            "scheduleTzParts",
            "scheduleTzWallToUtcMs",
            "scheduleQueryWindow",
            "packScheduleLanes",
            "filterScheduleItems",
            "computeBotScheduleLoad",
            "formatScheduleDisplayTitle",
            "buildScheduleCardElement",
            "renderScheduleTimelineGrid",
            "renderScheduleAgendaList",
            "updateScheduleActiveBotsToggle",
            "renderScheduleView",
            "loadSchedules",
        )
        prelude = r"""
var _scheduleStateStore = null;
var scheduleOpen = true;
let schedulePointerGesture = null;
let scheduleRenderDeferred = false;
const cancelSchedulePointerGesture = () => {};
const t = (ko, en) => ko;
function updateSchedulePendingBadge() {}
function updateScheduleToolbarUi() {}
function showToast() {}
function $(id) { return document.getElementById(id); }
function setScheduleScrollLeft() {}
function updateScheduleRangeLabelFromScroll() {}
function autoScrollScheduleDayView() {}
function requestAnimationFrame() {}
function openScheduleInspector() {}
function openScheduleEditDialog() {}
function openHubBotWithSchedulePrompt() {}
"""
        body = r"""
const calls = [];
let queue = [];
async function api(path) {
 calls.push(path);
 return queue.shift();
}
const st = getScheduleState();
st.anchorDate = new Date('2027-01-15T12:00:00.000Z');
st.timezone = 'Asia/Seoul';
queue = [
 { ok: true, timezone: 'Asia/Seoul', schedules: [], bots: [{ id: 'alpha', alias: 'Alpha Bot', status: 'online', role: 'bot' }], counts: { total: 0, pending: 0 }, themes: [], has_more: false, next_cursor: null },
];
await loadSchedules();
const firstTextEl = document.querySelector('.sched-bot-load-text');
const row1 = { id: 1, bot_id: 'alpha', theme: 'ops', title: 'one', scheduled_at: '2027-01-15T01:00:00.000Z', duration_min: 60, status: 'pending' };
queue = [
 { ok: true, timezone: 'Asia/Seoul', schedules: [row1], bots: [{ id: 'alpha', alias: 'Alpha Bot', status: 'online', role: 'bot' }], counts: { total: 2, pending: 2 }, themes: [], has_more: true, next_cursor: { after_scheduled_at: row1.scheduled_at, after_id: 1 } },
 Promise.reject(new Error('page two failed')),
];
await loadSchedules();
const failedTextEl = document.querySelector('.sched-bot-load-text');
console.log(JSON.stringify({
 initialText: firstTextEl && firstTextEl.textContent,
 initialComplete: true,
 failedText: failedTextEl && failedTextEl.textContent,
 failedComplete: getScheduleState().isComplete,
 calls: calls.length,
}));
"""
        out = _run_bun_json(_build_linkedom_harness(self.html, names, body, prelude=prelude, markup=True))
        self.assertEqual(out["initialText"], "여유")
        self.assertEqual(out["failedText"], "확인 중…")
        self.assertNotIn("여유", out["failedText"])
        self.assertFalse(out["failedComplete"])
        self.assertEqual(out["calls"], 3)


class BrowserLayoutVerificationTests(unittest.TestCase):
    """Real-Chrome viewport checks at 360px and 760px using a same-origin sized iframe."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.css = "\n".join(_extract_styles(cls.html))
        cls.markup = _extract_schedule_markup(cls.html).replace('class="schedule-space hidden"', 'class="schedule-space"')
        cls.function_src = "\n\n".join(
            _extract_top_level_function(cls.html, name)
            for name in (
                "packScheduleLanes",
                "computeBotScheduleLoad",
                "formatScheduleDisplayTitle",
                "buildScheduleCardElement",
                "renderScheduleTimelineGrid",
                "renderScheduleAgendaList",
            )
        )

    def _chrome_binary(self) -> str:
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            shutil.which("google-chrome") or "",
            shutil.which("chrome") or "",
        ]
        for candidate in candidates:
            if candidate and Path(candidate).exists():
                return candidate
        raise unittest.SkipTest("Google Chrome is required for real viewport layout verification")

    def _layout_results(self, width: int, mode: str) -> dict:
        script = """
let currentLang = 'ko';
const t = (ko, en) => (currentLang === 'en' ? en : ko);
""" + self.function_src + r"""
function payload() {
 return {
  timezone: 'Asia/Seoul',
  bots: [
   { id: 'alpha', alias: 'Alpha Very Long Bot Name', status: 'online', role: 'bot' },
   { id: 'beta', alias: 'Beta Bot', status: 'offline', role: 'bot' },
  ],
  schedules: [
   { id: 1, bot_id: 'alpha', theme: 'ops', title: 'overlap one', scheduled_at: '2027-01-15T01:00:00.000Z', duration_min: 120, status: 'pending' },
   { id: 2, bot_id: 'alpha', theme: 'ops', title: 'overlap two', scheduled_at: '2027-01-15T01:30:00.000Z', duration_min: 90, status: 'hold' },
   { id: 3, bot_id: 'alpha', theme: 'ops', title: 'done item', scheduled_at: '2027-01-15T03:00:00.000Z', duration_min: 30, status: 'done' },
   { id: 4, bot_id: 'beta', theme: 'ops', title: 'beta plan', scheduled_at: '2027-01-15T02:00:00.000Z', duration_min: 30, status: 'done' },
  ],
 };
}
function measureTimeline(lang) {
 currentLang = lang;
 const agenda = document.getElementById('schedAgendaView');
 if (agenda) agenda.hidden = true;
 renderScheduleTimelineGrid(document.getElementById('scheduleSpace'), payload(), {
  viewMode: 'day', anchorDate: '2027-01-15T12:00:00.000Z', nowMs: Date.parse('2027-01-15T12:00:00.000Z'),
  selectedId: null, activeBotsOnly: false, tz: 'Asia/Seoul', isComplete: true,
 }, {});
 const rail = document.querySelector('.sched-bot-row[data-bot-id="alpha"]');
 const grid = document.querySelector('.sched-grid-row[data-bot-id="alpha"]');
 const load = rail && rail.querySelector('.sched-bot-load');
 const loadText = rail && rail.querySelector('.sched-bot-load-text');
 const name = rail && rail.querySelector('.sched-bot-name');
 if (!rail || !grid || !load || !loadText || !name) throw new Error('timeline load rail missing');
 const rr = rail.getBoundingClientRect();
 const gr = grid.getBoundingClientRect();
 const lr = load.getBoundingClientRect();
 const nr = name.getBoundingClientRect();
 return {
  innerWidth,
  railHeight: rr.height,
  gridHeight: gr.height,
  topDelta: Math.abs(rr.top - gr.top),
  heightDelta: Math.abs(rr.height - gr.height),
  textClientWidth: loadText.clientWidth,
  textScrollWidth: loadText.scrollWidth,
  secondRow: lr.top > nr.top,
  loadInside: lr.right <= rr.right + 0.7 && lr.bottom <= rr.bottom + 0.7,
  loadWidth: lr.width,
  docOverflow: document.documentElement.scrollWidth - innerWidth,
  text: load.textContent,
  overlap: Boolean(load.querySelector('.sched-bot-overlap-pill')),
 };
}
function measureAgenda(lang) {
 currentLang = lang;
 const timeline = document.getElementById('schedTimelineScroll');
 if (timeline) timeline.style.display = 'none';
 const agenda = document.getElementById('schedAgendaView');
 agenda.hidden = false;
 renderScheduleAgendaList(agenda, payload(), {
  anchorDate: '2027-01-15T12:00:00.000Z', nowMs: Date.parse('2027-01-15T12:00:00.000Z'), tz: 'Asia/Seoul', isComplete: true,
 }, {});
 const strip = agenda.querySelector('.sched-agenda-load-strip');
 if (!strip) throw new Error('agenda load strip missing');
 const ar = agenda.getBoundingClientRect();
 const sr = strip.getBoundingClientRect();
 const items = Array.from(strip.querySelectorAll('.sched-agenda-load-item')).map(el => {
  const r = el.getBoundingClientRect();
  return { inside: r.right <= sr.right + 0.7 && r.bottom <= sr.bottom + 0.7, width: r.width, text: el.textContent };
 });
 return {
  innerWidth,
  firstClass: agenda.childNodes[0] && agenda.childNodes[0].className,
  stripInside: sr.right <= ar.right + 0.7,
  items,
  docOverflow: document.documentElement.scrollWidth - innerWidth,
  text: strip.textContent,
  pills: strip.querySelectorAll('.sched-bot-overlap-pill').length,
 };
}
const out = {};
try {
 const mode = document.body.dataset.mode;
 out.ko = mode === 'timeline' ? measureTimeline('ko') : measureAgenda('ko');
 out.en = mode === 'timeline' ? measureTimeline('en') : measureAgenda('en');
} catch (error) {
 out.error = String((error && error.stack) || error);
}
document.getElementById('out').textContent = JSON.stringify(out);
"""
        inner = (
            '<!doctype html><html><head><meta charset="utf-8"><style>'
            + self.css
            + '</style></head><body class="schedule-mode" data-mode="'
            + mode
            + '">'
            + self.markup
            + '<pre id="out"></pre><script>'
            + script
            + '</script></body></html>'
        )
        outer = f"""<!doctype html><html><body><pre id="final">pending</pre><iframe id="f" style="width:{width}px;height:850px;border:0" srcdoc="{html_lib.escape(inner, quote=True)}"></iframe><script>
const f = document.getElementById('f');
f.addEventListener('load', () => {{
 document.getElementById('final').textContent = f.contentDocument.getElementById('out').textContent;
}});
</script></body></html>"""
        chrome = self._chrome_binary()
        with tempfile.TemporaryDirectory() as td:
            page = Path(td) / "layout.html"
            page.write_text(outer, encoding="utf-8")
            cmd = [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--user-data-dir=" + str(Path(td) / "profile"),
                "--window-size=800,900",
                "--virtual-time-budget=500",
                "--timeout=1000",
                "--dump-dom",
                page.as_uri(),
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=25)
                stdout = proc.stdout
                if proc.returncode != 0:
                    # Some macOS Chrome builds emit the completed DOM and then exit 2 while
                    # tearing down their temporary headless profile. Accept that benign race
                    # only when the final measurement payload is already present.
                    self.assertEqual(proc.returncode, 2, proc.stderr[-1000:])
                    self.assertIn('<pre id="final">{', stdout, proc.stderr[-1000:])
            except subprocess.TimeoutExpired as exc:
                # Some macOS Chrome builds print the completed DOM and then hang in teardown.
                # The measurement is valid only if the final JSON is already present in stdout.
                stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                self.assertIn('<pre id="final">{', stdout, (exc.stderr or "")[-1000:] if isinstance(exc.stderr, str) else "")
        match = re.search(r'<pre id="final">(.*?)</pre>', stdout, re.S)
        self.assertIsNotNone(match, stdout[-1000:])
        result = json.loads(html_lib.unescape(match.group(1)))
        self.assertNotIn("error", result, result.get("error"))
        return result

    def test_real_chrome_timeline_second_row_fit_ko_en_360_and_760(self) -> None:
        for width in (360, 760):
            with self.subTest(width=width):
                result = self._layout_results(width, "timeline")
                for lang in ("ko", "en"):
                    with self.subTest(width=width, lang=lang):
                        item = result[lang]
                        self.assertEqual(item["innerWidth"], width)
                        self.assertGreater(item["railHeight"], 40)
                        self.assertGreater(item["gridHeight"], 40)
                        self.assertLessEqual(item["topDelta"], 0.75)
                        self.assertLessEqual(item["heightDelta"], 0.75)
                        self.assertLessEqual(item["textScrollWidth"], item["textClientWidth"] + 1)
                        self.assertTrue(item["secondRow"])
                        self.assertTrue(item["loadInside"])
                        self.assertGreater(item["loadWidth"], 20)
                        self.assertLessEqual(item["docOverflow"], 1)
                        self.assertTrue(item["overlap"])
                        self.assertIn("중복" if lang == "ko" else "Overlap", item["text"])

    def test_real_chrome_agenda_load_strip_fit_ko_en_360_and_760(self) -> None:
        for width in (360, 760):
            with self.subTest(width=width):
                result = self._layout_results(width, "agenda")
                for lang in ("ko", "en"):
                    with self.subTest(width=width, lang=lang):
                        item = result[lang]
                        self.assertEqual(item["innerWidth"], width)
                        self.assertEqual(item["firstClass"], "sched-agenda-load-strip")
                        self.assertTrue(item["stripInside"])
                        self.assertLessEqual(item["docOverflow"], 1)
                        self.assertEqual(len(item["items"]), 2)
                        self.assertTrue(all(entry["inside"] and entry["width"] > 20 for entry in item["items"]))
                        self.assertEqual(item["pills"], 1)
                        self.assertIn("중복" if lang == "ko" else "Overlap", item["text"])


if __name__ == "__main__":
    unittest.main()
