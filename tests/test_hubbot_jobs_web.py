"""Static and behavior tests for the HubBot background jobs dashboard UI.

Covers the ``작업 (Jobs)`` tab inside ``dialog#hubbotSettingsDialog``:

1. every inline ``<script>`` block still passes ``node --check``,
2. the jobs tab/panel, runtime header strip, filter chips, and ``#hubbotNeedsYouJobsBtn``
   pill exist with accessible ARIA roles and labels,
3. ``class="hubbot-tab"`` count remains 3 and ``HUBBOT_TAB_IDS`` / ``HUBBOT_PANEL_IDS``
   preserve their exact literals and extend cleanly via ``.push(...)``,
4. zero ``innerHTML`` / ``outerHTML`` / ``insertAdjacentHTML`` / ``document.write``
   anywhere in the jobs module (pure DOM builders only),
5. ``normalizeHubBotJob``, runtime badge derivation (including ``rust-rig`` fallback),
   filters, counters, steering payloads, confirm-gated cancel with explicit ``{}`` JSON
   body, and graceful 404/503 error handling behave deterministically under Node,
6. KO/EN i18n strings and ``tabular-nums`` + design-token CSS rules are wired.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"

JOBS_START = "/* HUBBOT_JOBS_START */"
JOBS_END = "/* HUBBOT_JOBS_END */"

FORBIDDEN_DOM_WRITERS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write")

TAB_IDS_LITERAL = "const HUBBOT_TAB_IDS = ['hubbotTabSub', 'hubbotTabKey', 'hubbotTabOps', 'hubbotTabMemories', 'hubbotTabMissions'];"
PANEL_IDS_LITERAL = "const HUBBOT_PANEL_IDS = ['hubbotPanelSub', 'hubbotPanelKey', 'hubbotPanelOps', 'hubbotPanelMemories', 'hubbotPanelMissions'];"


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_between(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start) + len(end_marker)
    return text[start:end]


def _extract_dialog(html: str) -> str:
    start = html.index('<dialog id="hubbotSettingsDialog"')
    end = html.index("</dialog>", start)
    return html[start:end]


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for HubBot jobs behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


NODE_STUBS = r"""
let __lang = 'ko';
const text = value => (value == null ? '' : String(value));
const t = (ko, en) => (__lang === 'en' ? en : ko);
const hubBotPlainObject = value => (value && typeof value === 'object' && !Array.isArray(value)) ? value : null;
const hubBotCount = value => {
 const n = Number(value);
 return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
};
const clipText = (value, max) => {
 const clean = text(value).replace(/\s+/g, ' ').trim();
 const limit = Number(max) || 24;
 return clean.length > limit ? clean.slice(0, Math.max(1, limit - 1)) + '…' : clean;
};
const hubBotApiStatus = error => {
 const code = error && typeof error === 'object' ? Number(error.status) : NaN;
 return Number.isFinite(code) ? code : 0;
};
const isHubBotEndpointMissing = error => {
 const code = hubBotApiStatus(error);
 return code === 404 || code === 405 || code === 501;
};
"""


class HubBotJobsStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.dialog = _extract_dialog(cls.html)
        cls.jobs_block = _extract_between(cls.html, JOBS_START, JOBS_END)

    def test_all_script_blocks_pass_node_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for inline script checks")
        scripts = _extract_scripts(self.html)
        self.assertGreaterEqual(len(scripts), 2)
        for idx, script in enumerate(scripts):
            if not script.strip():
                continue
            with self.subTest(script_index=idx):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
                    self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check: {proc.stderr}")

    def test_jobs_tab_and_panel_are_inside_the_settings_dialog(self) -> None:
        for token in (
            'id="hubbotTabJobs"',
            'class="hubbot-tab hubbot-tab-extra"',
            'role="tab"',
            'aria-controls="hubbotPanelJobs"',
            'id="hubbotTabJobsCount"',
            'id="hubbotPanelJobs"',
            'role="tabpanel"',
            'aria-labelledby="hubbotTabJobs"',
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.dialog)

        panel_tag = re.search(r'<section id="hubbotPanelJobs"[^>]*>', self.dialog)
        self.assertIsNotNone(panel_tag)
        assert panel_tag is not None
        self.assertIn('role="tabpanel"', panel_tag.group(0))
        self.assertIn('aria-labelledby="hubbotTabJobs"', panel_tag.group(0))
        self.assertIn("hidden", panel_tag.group(0))

        # Exact class="hubbot-tab" count MUST remain 3 across the dialog and document.
        self.assertEqual(self.dialog.count('class="hubbot-tab"'), 3)
        self.assertEqual(self.html.count('class="hubbot-tab"'), 3)

        # Ordering: Routines precedes Jobs for both tabs and panels.
        self.assertLess(self.dialog.index('id="hubbotTabRoutines"'), self.dialog.index('id="hubbotTabJobs"'))
        self.assertLess(self.dialog.index('id="hubbotPanelRoutines"'), self.dialog.index('id="hubbotPanelJobs"'))

    def test_tab_registry_literals_are_preserved_and_extended_with_push(self) -> None:
        self.assertIn(TAB_IDS_LITERAL, self.html)
        self.assertIn(PANEL_IDS_LITERAL, self.html)
        self.assertRegex(
            self.html,
            r"const HUBBOT_TAB_IDS = \[[^\]]*\];\nHUBBOT_TAB_IDS\.push\('hubbotTabRoutines'\);\nHUBBOT_TAB_IDS\.push\('hubbotTabJobs'\);",
        )
        self.assertRegex(
            self.html,
            r"const HUBBOT_PANEL_IDS = \[[^\]]*\];\nHUBBOT_PANEL_IDS\.push\('hubbotPanelRoutines'\);\nHUBBOT_PANEL_IDS\.push\('hubbotPanelJobs'\);",
        )

    def test_header_strip_filters_and_accessibility_markup(self) -> None:
        panel = self.dialog[self.dialog.index('id="hubbotPanelJobs"') : self.dialog.index('id="hubbotSettingsStatus"')]
        for token in (
            'id="hubbotJobsIntro"',
            'id="hubbotJobsHeader" class="hubbot-jobs-head" aria-live="polite"',
            'id="hubbotJobsRuntimePill"',
            'id="hubbotJobsCounters"',
            'id="hubbotJobsRefreshBtn"',
            'id="hubbotJobsFilters" class="hubbot-jobs-filters" role="group"',
            'id="hubbotJobFilterAll"',
            'id="hubbotJobFilterActive"',
            'id="hubbotJobFilterCompleted"',
            'id="hubbotJobFilterFailed"',
            'data-job-filter="all" aria-pressed="true"',
            'data-job-filter="active" aria-pressed="false"',
            'data-job-filter="completed" aria-pressed="false"',
            'data-job-filter="failed_cancelled" aria-pressed="false"',
            'id="hubbotJobsStatus" class="inline-status" role="status" aria-live="polite" hidden',
            'id="hubbotJobList" class="hubbot-ops-list" role="list" aria-live="polite"',
        ):
            with self.subTest(token=token):
                self.assertIn(token, panel)

        refresh_btn = re.search(r'<button type="button" id="hubbotJobsRefreshBtn"[^>]*>(.*?)</button>', panel, re.S)
        self.assertIsNotNone(refresh_btn)
        assert refresh_btn is not None
        self.assertIn('aria-label="', refresh_btn.group(0))
        self.assertIn('data-kub-ico="refresh"', refresh_btn.group(1))
        self.assertIn("새로고침", refresh_btn.group(1))

    def test_needs_you_jobs_pill_deep_links_to_jobs_tab(self) -> None:
        self.assertIn('id="hubbotNeedsYouJobsBtn"', self.html)
        self.assertIn("cqtOpenHubBotTab('hubbotTabJobs')", self.html)
        bar_start = self.html.index('id="hubbotNeedsYouBar"')
        bar_end = self.html.index('class="ktm-log-wrap"', bar_start)
        bar_slice = self.html[bar_start:bar_end]
        self.assertIn('id="hubbotNeedsYouJobsBtn"', bar_slice)
        pill = re.search(r'<button type="button" id="hubbotNeedsYouJobsBtn"[^>]*>(.*?)</button>', bar_slice, re.S)
        self.assertIsNotNone(pill)
        assert pill is not None
        self.assertIn("hidden", pill.group(0))
        self.assertIn("작업 (0)", pill.group(1))

    def test_tab_activation_and_dialog_open_wiring(self) -> None:
        activate_start = self.html.index("function activateHubBotTab(tabId, moveFocus = false)")
        activate_end = self.html.index("async function loadHubBotConfig(", activate_start)
        activate_fn = self.html[activate_start:activate_end]
        self.assertIn("if (target === 'hubbotTabJobs') void loadHubBotJobs(true);", activate_fn)

        open_start = self.html.index("async function openHubBotSettingsDialog(")
        open_end = self.html.index("function closeHubBotSettingsDialog(", open_start)
        open_fn = self.html[open_start:open_end]
        self.assertIn("renderHubBotJobs();", open_fn)
        self.assertIn("if (tabId !== 'hubbotTabJobs') void loadHubBotJobs(false);", open_fn)

    def test_zero_html_writers_and_paste_preserved_in_jobs_code(self) -> None:
        for forbidden in FORBIDDEN_DOM_WRITERS:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.jobs_block)
        self.assertNotIn("onclick=", self.jobs_block)
        self.assertNotIn("onpaste=", self.jobs_block)
        self.assertNotIn("addEventListener('paste'", self.jobs_block)
        self.assertIn("host.replaceChildren();", self.jobs_block)
        self.assertIn("el('div', 'hubbot-ops-item'", self.jobs_block)
        self.assertIn("createKubaiIcon('refresh'", self.jobs_block)
        self.assertIn("createKubaiIcon('reply'", self.jobs_block)
        self.assertIn("createKubaiIcon('stop'", self.jobs_block)
        self.assertIn("setAttribute('role', 'alert')", self.jobs_block)
        self.assertIn("setAttribute('aria-describedby'", self.jobs_block)

    def test_api_contract_and_confirm_gated_cancel_with_explicit_json_body(self) -> None:
        for token in (
            "hubBotOptionalGet('/api/hubbot/runtime')",
            "hubBotOptionalGet('/api/hubbot/jobs?limit=50')",
            "api('/api/hubbot/jobs/' + encodeURIComponent(job.id) + '/message'",
            "body: JSON.stringify({ message: trimmed })",
            "api('/api/hubbot/jobs/' + encodeURIComponent(job.id) + '/cancel'",
            "body: JSON.stringify({})",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.jobs_block)

        cancel_start = self.jobs_block.index("async function cancelHubBotJob(")
        cancel_end = self.jobs_block.index("function renderHubBotJobs()", cancel_start)
        cancel_fn = self.jobs_block[cancel_start:cancel_end]
        self.assertIn("window.confirm(t(", cancel_fn)
        self.assertIn("if (!confirmed) return false;", cancel_fn)
        self.assertLess(cancel_fn.index("window.confirm(t("), cancel_fn.index("/cancel"))
        self.assertIn("body: JSON.stringify({})", cancel_fn)

    def test_bilingual_labels_and_styles_with_tabular_nums(self) -> None:
        for token in (
            "setTxt('#hubbotTabJobs .hubbot-tab-lbl', '작업', 'Jobs');",
            "setTxt('#hubbotNeedsYouJobsBtn .kub-lbl', '작업 (0)', 'Jobs (0)');",
            "setTxt('#hubbotJobsIntro',",
            "setTxt('#hubbotJobsRefreshBtn .kub-lbl', '새로고침', 'Refresh');",
            "setTxt('#hubbotJobFilterAll', '전체', 'All');",
            "setTxt('#hubbotJobFilterActive', '진행 중', 'Active');",
            "setTxt('#hubbotJobFilterCompleted', '완료', 'Completed');",
            "setTxt('#hubbotJobFilterFailed', '실패/취소', 'Failed/Cancelled');",
            "if (typeof renderHubBotJobs === 'function') renderHubBotJobs();",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.html)

        # Never clobber icon slots via root setTxt on icon buttons.
        self.assertNotIn("setTxt('#hubbotJobsRefreshBtn',", self.html)
        self.assertNotIn("setTxt('#hubbotNeedsYouJobsBtn',", self.html)
        self.assertNotIn("setTxt('#hubbotTabJobs',", self.html)

        for pair in (
            "Rust 엔진 정상",
            "Rust engine healthy",
            "Bun 폴백 대기",
            "Bun fallback standby",
            "Bun 런타임",
            "Bun runtime",
            "지시 전송",
            "Send steer",
            "취소",
            "Cancel",
            "새로고침",
            "Refresh",
            "rust_runtime_unavailable",
        ):
            with self.subTest(pair=pair):
                self.assertIn(pair, self.jobs_block)

        css_start = self.html.index("/* --- HubBot background jobs panel --- */")
        css_end = self.html.index("/* --- Chat document cards:", css_start)
        css_block = self.html[css_start:css_end]
        self.assertIn("font-variant-numeric:tabular-nums", css_block)
        self.assertIn("var(--r-pill)", css_block)
        self.assertIn("var(--r-md)", css_block)
        self.assertIn("var(--r-sm)", css_block)
        self.assertIn("var(--border)", css_block)
        self.assertIn("var(--cyan)", css_block)
        self.assertNotIn("gradient", css_block)
        self.assertNotIn("box-shadow", css_block)


class HubBotJobsBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.jobs_block = _extract_between(cls.html, JOBS_START, JOBS_END)

    def _run(self, body: str) -> dict:
        return _run_node_json(NODE_STUBS + self.jobs_block + "\n" + body)

    def test_normalize_job_fields_aliases_and_steering_notes(self) -> None:
        result = self._run(
            """
const rustJob = normalizeHubBotJob({
 id: 42,
 kind: 'detached_turn',
 status: 'running',
 title: 'Analyze logs',
 prompt: 'Check recent errors',
 source_room_id: 'hubbot:main',
 batch_id: 'batch-9',
 progress_detail: 'Scanning 3/5 shards',
 steering_notes_json: '["focus on 5xx","skip debug"]',
 created_at: '2026-04-01T10:00:00Z',
 started_at: '2026-04-01T10:00:05Z',
});
const aliased = normalizeHubBotJob({
 job_id: 'job-7',
 kind: 'subagent',
 status: 'canceled',
 name: 'Draft report',
 request: 'Summarize Q1',
 room_id: 'room-1',
 last_error: 'user stopped',
 steering_notes_json: 'not-valid-json',
});
const completed = normalizeHubBotJob({
 id: '8',
 kind: 'routine',
 status: 'done',
 title: 'Hourly check',
 summary: 'All green',
 steering_notes: [{ message: 'keep brief' }, '  done  '],
});
console.log(JSON.stringify({ rustJob, aliased, completed }));
"""
        )
        self.assertEqual(result["rustJob"]["id"], "42")
        self.assertEqual(result["rustJob"]["kind"], "detached_turn")
        self.assertEqual(result["rustJob"]["status"], "running")
        self.assertEqual(result["rustJob"]["room_id"], "hubbot:main")
        self.assertEqual(result["rustJob"]["batch_id"], "batch-9")
        self.assertEqual(result["rustJob"]["progress_detail"], "Scanning 3/5 shards")
        self.assertEqual(result["rustJob"]["steering_notes"], ["focus on 5xx", "skip debug"])

        self.assertEqual(result["aliased"]["id"], "job-7")
        self.assertEqual(result["aliased"]["kind"], "subagent")
        self.assertEqual(result["aliased"]["status"], "cancelled")
        self.assertEqual(result["aliased"]["title"], "Draft report")
        self.assertEqual(result["aliased"]["prompt"], "Summarize Q1")
        self.assertEqual(result["aliased"]["room_id"], "room-1")
        self.assertEqual(result["aliased"]["error"], "user stopped")
        self.assertEqual(result["aliased"]["steering_notes"], [])

        self.assertEqual(result["completed"]["kind"], "routine")
        self.assertEqual(result["completed"]["status"], "completed")
        self.assertEqual(result["completed"]["result_summary"], "All green")
        self.assertEqual(result["completed"]["steering_notes"], ["keep brief", "done"])

    def test_job_list_normalizer_handles_all_response_shapes(self) -> None:
        result = self._run(
            """
console.log(JSON.stringify({
 wrapped: hubBotJobList({ ok: true, jobs: [{ id: 1, title: 'A' }, { id: '2', title: 'B' }], runtime: 'rust-rig' }).map(j => j.id),
 array: hubBotJobList([{ id: 3, prompt: 'P' }]).map(j => j.id),
 items: hubBotJobList({ items: [{ job_id: '4', title: 'X' }] }).map(j => j.id),
 filtered: hubBotJobList({ jobs: [null, {}, { id: '' }, { id: 5, title: 'Valid' }] }).map(j => j.id),
 empty: hubBotJobList(null),
 single: hubBotJobFromResponse({ ok: true, job: { id: 9, status: 'cancelled', title: 'Stopped' } }),
 missing: hubBotJobFromResponse({ ok: true }),
}));
"""
        )
        self.assertEqual(result["wrapped"], ["1", "2"])
        self.assertEqual(result["array"], ["3"])
        self.assertEqual(result["items"], ["4"])
        self.assertEqual(result["filtered"], ["5"])
        self.assertEqual(result["empty"], [])
        self.assertEqual(result["single"]["id"], "9")
        self.assertEqual(result["single"]["status"], "cancelled")
        self.assertIsNone(result["missing"])

    def test_runtime_badge_states_and_rust_rig_fallback_in_ko_and_en(self) -> None:
        result = self._run(
            """
const healthyRt = normalizeHubBotRuntime({ ok: true, runtime: 'rust', rust_healthy: true, rust_health: { active_jobs: 2 } }, { jobs: [], runtime: 'rust-rig' });
const fallbackRt = normalizeHubBotRuntime({ ok: true, runtime: 'rust', rust_healthy: false }, { jobs: [], runtime: 'rust' });
const bunRt = normalizeHubBotRuntime({ ok: true, runtime: 'bun', rust_healthy: false }, { jobs: [], runtime: 'bun' });
const rigOnlyRt = normalizeHubBotRuntime(null, { ok: true, jobs: [], runtime: 'rust-rig' });
const rustOnlyUnhealthyRt = normalizeHubBotRuntime(null, { ok: true, jobs: [], runtime: 'rust' });

__lang = 'ko';
const ko = {
 healthy: hubBotRuntimeBadgeInfo(healthyRt),
 fallback: hubBotRuntimeBadgeInfo(fallbackRt),
 bun: hubBotRuntimeBadgeInfo(bunRt),
 rigOnly: hubBotRuntimeBadgeInfo(rigOnlyRt),
 rustOnlyUnhealthy: hubBotRuntimeBadgeInfo(rustOnlyUnhealthyRt),
};
__lang = 'en';
const en = {
 healthy: hubBotRuntimeBadgeInfo(healthyRt),
 fallback: hubBotRuntimeBadgeInfo(fallbackRt),
 bun: hubBotRuntimeBadgeInfo(bunRt),
};
console.log(JSON.stringify({ ko, en }));
"""
        )
        self.assertEqual(result["ko"]["healthy"]["label"], "Rust 엔진 정상")
        self.assertEqual(result["ko"]["healthy"]["className"], "is-healthy")
        self.assertEqual(result["ko"]["fallback"]["label"], "Bun 폴백 대기")
        self.assertEqual(result["ko"]["fallback"]["className"], "is-fallback")
        self.assertEqual(result["ko"]["bun"]["label"], "Bun 런타임")
        self.assertEqual(result["ko"]["bun"]["className"], "is-bun")
        self.assertEqual(result["ko"]["rigOnly"]["label"], "Rust 엔진 정상")
        self.assertEqual(result["ko"]["rustOnlyUnhealthy"]["label"], "Bun 폴백 대기")

        self.assertEqual(result["en"]["healthy"]["label"], "Rust engine healthy")
        self.assertEqual(result["en"]["fallback"]["label"], "Bun fallback standby")
        self.assertEqual(result["en"]["bun"]["label"], "Bun runtime")

    def test_counts_filters_status_labels_and_duration(self) -> None:
        result = self._run(
            """
const jobs = [
 normalizeHubBotJob({ id: 1, status: 'running', kind: 'background', started_at: '2026-04-01T10:00:00Z' }),
 normalizeHubBotJob({ id: 2, status: 'queued', kind: 'subagent', created_at: '2026-04-01T10:01:00Z' }),
 normalizeHubBotJob({ id: 3, status: 'completed', kind: 'detached_turn', started_at: '2026-04-01T09:00:00Z', finished_at: '2026-04-01T09:02:15Z' }),
 normalizeHubBotJob({ id: 4, status: 'failed', kind: 'routine', started_at: '2026-04-01T08:00:00Z', finished_at: '2026-04-01T09:05:00Z' }),
 normalizeHubBotJob({ id: 5, status: 'cancelled', kind: 'background', started_at: '2026-04-01T07:00:00Z', finished_at: '2026-04-01T07:00:09Z' }),
];
const counts = hubBotJobCounts(jobs);
const waitingJob = normalizeHubBotJob({ id: 6, status: 'waiting', kind: 'detached_turn', progress_detail: '2단계 대기: 검토' });
const countsWithWaiting = hubBotJobCounts(jobs.concat([waitingJob]));
__lang = 'ko';
const countersKo = hubBotJobCountersText(counts);
const countersWaitingKo = hubBotJobCountersText(countsWithWaiting);
const labelsKo = ['queued', 'running', 'waiting', 'completed', 'failed', 'cancelled'].map(hubBotJobStatusLabel);
__lang = 'en';
const countersEn = hubBotJobCountersText(counts);
const countersWaitingEn = hubBotJobCountersText(countsWithWaiting);
const labelsEn = ['queued', 'running', 'waiting', 'completed', 'failed', 'cancelled'].map(hubBotJobStatusLabel);
console.log(JSON.stringify({
 counts,
 countsWithWaiting,
 countersKo,
 countersEn,
 countersWaitingKo,
 countersWaitingEn,
 labelsKo,
 labelsEn,
 waitingStatus: waitingJob.status,
 waitingIsActive: isHubBotJobActive(waitingJob),
 all: filterHubBotJobs(jobs, 'all').map(j => j.id),
 active: filterHubBotJobs(jobs.concat([waitingJob]), 'active').map(j => j.id),
 completed: filterHubBotJobs(jobs, 'completed').map(j => j.id),
 failedCancelled: filterHubBotJobs(jobs, 'failed_cancelled').map(j => j.id),
 durRunning: hubBotJobDurationText(jobs[0], Date.parse('2026-04-01T10:00:45Z')),
 durMins: hubBotJobDurationText(jobs[2]),
 durHours: hubBotJobDurationText(jobs[3]),
 durSecs: hubBotJobDurationText(jobs[4]),
}));
"""
        )
        self.assertEqual(result["counts"], {"running": 1, "queued": 1, "waiting": 0, "active": 2, "completed": 1, "failed": 1, "cancelled": 1, "total": 5})
        self.assertEqual(result["countsWithWaiting"], {"running": 1, "queued": 1, "waiting": 1, "active": 3, "completed": 1, "failed": 1, "cancelled": 1, "total": 6})
        self.assertEqual(result["waitingStatus"], "waiting")
        self.assertTrue(result["waitingIsActive"])
        self.assertEqual(result["countersKo"], "실행 중 1 · 대기 1 · 전체 5")
        self.assertEqual(result["countersEn"], "Running 1 · Queued 1 · Total 5")
        self.assertEqual(result["countersWaitingKo"], "실행 중 1 · 진행 대기 1 · 대기 1 · 전체 6")
        self.assertEqual(result["countersWaitingEn"], "Running 1 · Waiting 1 · Queued 1 · Total 6")
        self.assertEqual(result["labelsKo"], ["대기 중", "실행 중", "진행 대기", "완료", "실패", "취소됨"])
        self.assertEqual(result["labelsEn"], ["Queued", "Running", "Waiting", "Completed", "Failed", "Cancelled"])
        self.assertEqual(result["all"], ["1", "2", "3", "4", "5"])
        self.assertEqual(result["active"], ["1", "2", "6"])
        self.assertEqual(result["completed"], ["3"])
        self.assertEqual(result["failedCancelled"], ["4", "5"])
        self.assertEqual(result["durRunning"], "45s")
        self.assertEqual(result["durMins"], "2m 15s")
        self.assertEqual(result["durHours"], "1h 05m")
        self.assertEqual(result["durSecs"], "9s")

    def test_load_jobs_handles_legacy_404_and_live_runtime_fetch(self) -> None:
        result = self._run(
            """
const calls = [];
const statuses = [];
const hubBotSnapshot = () => ({ mode: 'autonomous' });
const status = (id, msg, kind) => statuses.push({ id, msg, kind });
let mockResponses = {};
const hubBotOptionalGet = async path => {
 calls.push(path);
 return path in mockResponses ? mockResponses[path] : null;
};

(async () => {
 // 1. Legacy hub: both endpoints return null (404/405/501 swallowed by hubBotOptionalGet).
 mockResponses = {};
 await loadHubBotJobs(true);
 const legacyState = {
  available: hubBotJobsAvailable,
  count: hubBotJobsCache.length,
  runtime: hubBotRuntimeCache.runtime,
 };

 // 2. Modern Rust hub: both runtime and jobs succeed.
 mockResponses = {
  '/api/hubbot/runtime': { ok: true, runtime: 'rust', rust_healthy: true, rust_health: { active_jobs: 1, running_jobs: 1, queued_jobs: 0, total_jobs: 2 } },
  '/api/hubbot/jobs?limit=50': { ok: true, runtime: 'rust-rig', jobs: [
   { id: 10, title: 'Deep audit', status: 'running', kind: 'background', progress_detail: 'Step 2/4' },
   { id: 11, title: 'Summary', status: 'completed', kind: 'detached_turn', result_summary: 'Done' },
  ] },
 };
 await loadHubBotJobs(true);
 const liveState = {
  available: hubBotJobsAvailable,
  count: hubBotJobsCache.length,
  activeCount: hubBotActiveJobCount(),
  badge: hubBotRuntimeBadgeInfo(hubBotRuntimeCache),
 };
 console.log(JSON.stringify({ calls, legacyState, liveState, statuses }));
})();
"""
        )
        self.assertEqual(
            result["calls"],
            ["/api/hubbot/runtime", "/api/hubbot/jobs?limit=50", "/api/hubbot/runtime", "/api/hubbot/jobs?limit=50"],
        )
        self.assertFalse(result["legacyState"]["available"])
        self.assertEqual(result["legacyState"]["count"], 0)
        self.assertTrue(result["liveState"]["available"])
        self.assertEqual(result["liveState"]["count"], 2)
        self.assertEqual(result["liveState"]["activeCount"], 1)
        self.assertEqual(result["liveState"]["badge"]["label"], "Rust 엔진 정상")

    def test_steer_job_validation_payload_and_503_error_handling(self) -> None:
        result = self._run(
            """
const apiCalls = [];
let nextApiBehavior = null;
const api = async (path, opts) => {
 apiCalls.push({ path, opts });
 if (nextApiBehavior) return nextApiBehavior(path, opts);
 return { ok: true };
};
const status = () => {};
const makeNode = () => {
 const attrs = {};
 return {
  value: '',
  textContent: '',
  hidden: true,
  disabled: false,
  focused: false,
  attrs,
  focus() { this.focused = true; },
  setAttribute(k, v) { attrs[k] = String(v); },
  removeAttribute(k) { delete attrs[k]; },
 };
};

(async () => {
 const job = normalizeHubBotJob({ id: 42, title: 'Audit', status: 'running' });
 hubBotJobsCache = [job];

 // 1. Blank input rejected inline without calling API.
 const err1 = makeNode();
 const inp1 = makeNode();
 const btn1 = makeNode();
 const emptyOk = await steerHubBotJob(job, '   ', { inputNode: inp1, buttonNode: btn1, errorNode: err1 });
 const afterEmpty = { emptyOk, apiCount: apiCalls.length, errHidden: err1.hidden, errText: err1.textContent, invalid: inp1.attrs['aria-invalid'], focused: inp1.focused };

 // 2. Valid steer sends exact JSON {"message": ...} and updates cache.
 const err2 = makeNode();
 const inp2 = makeNode();
 inp2.value = 'prioritize auth module';
 const btn2 = makeNode();
 nextApiBehavior = async () => ({
  ok: true,
  job: { id: 42, title: 'Audit', status: 'running', steering_notes_json: '["prioritize auth module"]' },
 });
 const sentOk = await steerHubBotJob(job, '  prioritize auth module  ', { inputNode: inp2, buttonNode: btn2, errorNode: err2 });
 const afterSend = {
  sentOk,
  call: apiCalls[0],
  notes: hubBotJobsCache[0].steering_notes,
  clearedInput: inp2.value,
  errHidden: err2.hidden,
 };

 // 3. 503 rust_runtime_unavailable surfaces inline error right next to control and re-enables button.
 const err3 = makeNode();
 const inp3 = makeNode();
 const btn3 = makeNode();
 nextApiBehavior = async () => {
  const err = new Error('HTTP 503 · rust_runtime_unavailable');
  err.status = 503;
  err.code = 'rust_runtime_unavailable';
  throw err;
 };
 const failOk = await steerHubBotJob(job, 'check again', { inputNode: inp3, buttonNode: btn3, errorNode: err3 });
 const after503 = {
  failOk,
  errHidden: err3.hidden,
  errText: err3.textContent,
  btnDisabled: btn3.disabled,
  invalid: inp3.attrs['aria-invalid'],
  cachedErr: hubBotJobErrors['42'],
 };

 console.log(JSON.stringify({ afterEmpty, afterSend, after503 }));
})();
"""
        )
        self.assertFalse(result["afterEmpty"]["emptyOk"])
        self.assertEqual(result["afterEmpty"]["apiCount"], 0)
        self.assertFalse(result["afterEmpty"]["errHidden"])
        self.assertTrue(result["afterEmpty"]["errText"])
        self.assertEqual(result["afterEmpty"]["invalid"], "true")
        self.assertTrue(result["afterEmpty"]["focused"])

        self.assertTrue(result["afterSend"]["sentOk"])
        self.assertEqual(result["afterSend"]["call"]["path"], "/api/hubbot/jobs/42/message")
        self.assertEqual(result["afterSend"]["call"]["opts"]["method"], "POST")
        self.assertEqual(json.loads(result["afterSend"]["call"]["opts"]["body"]), {"message": "prioritize auth module"})
        self.assertEqual(result["afterSend"]["notes"], ["prioritize auth module"])
        self.assertEqual(result["afterSend"]["clearedInput"], "")
        self.assertTrue(result["afterSend"]["errHidden"])

        self.assertFalse(result["after503"]["failOk"])
        self.assertFalse(result["after503"]["errHidden"])
        self.assertIn("503", result["after503"]["errText"])
        self.assertFalse(result["after503"]["btnDisabled"])
        self.assertEqual(result["after503"]["invalid"], "true")
        self.assertIn("503", result["after503"]["cachedErr"])

    def test_cancel_job_requires_confirm_sends_empty_json_object_and_handles_503(self) -> None:
        result = self._run(
            """
const apiCalls = [];
const confirmPrompts = [];
let confirmResult = false;
let nextApiBehavior = null;
globalThis.window = {
 confirm(msg) {
  confirmPrompts.push(msg);
  return confirmResult;
 },
};
const api = async (path, opts) => {
 apiCalls.push({ path, opts });
 if (nextApiBehavior) return nextApiBehavior(path, opts);
 return { ok: true };
};
const status = () => {};
const makeNode = () => ({
 textContent: '',
 hidden: true,
 disabled: false,
 attrs: {},
 setAttribute(k, v) { this.attrs[k] = String(v); },
 removeAttribute(k) { delete this.attrs[k]; },
});

(async () => {
 const job = normalizeHubBotJob({ id: 77, title: 'Long crawl', status: 'running' });
 hubBotJobsCache = [job];

 // 1. Confirm declined -> no network call.
 confirmResult = false;
 const declined = await cancelHubBotJob(job, { buttonNode: makeNode(), errorNode: makeNode() });
 const afterDecline = { declined, apiCount: apiCalls.length, prompts: confirmPrompts.length };

 // 2. Confirm accepted -> POST /api/hubbot/jobs/77/cancel with explicit '{}' JSON body.
 confirmResult = true;
 nextApiBehavior = async () => ({ ok: true, job: { id: 77, title: 'Long crawl', status: 'cancelled' } });
 const accepted = await cancelHubBotJob(job, { buttonNode: makeNode(), errorNode: makeNode() });
 const afterAccept = {
  accepted,
  call: apiCalls[0],
  statusAfter: hubBotJobsCache[0].status,
 };

 // 3. Confirm accepted + 503 rust_runtime_unavailable -> inline error shown, button re-enabled.
 const job2 = normalizeHubBotJob({ id: 88, title: 'Build index', status: 'queued' });
 hubBotJobsCache.push(job2);
 const errNode = makeNode();
 const btnNode = makeNode();
 nextApiBehavior = async () => {
  const err = new Error('HTTP 503 · rust_runtime_unavailable');
  err.status = 503;
  err.code = 'rust_runtime_unavailable';
  throw err;
 };
 const failed503 = await cancelHubBotJob(job2, { buttonNode: btnNode, errorNode: errNode });
 const after503 = {
  failed503,
  errHidden: errNode.hidden,
  errText: errNode.textContent,
  btnDisabled: btnNode.disabled,
 };

 console.log(JSON.stringify({ afterDecline, afterAccept, after503 }));
})();
"""
        )
        self.assertFalse(result["afterDecline"]["declined"])
        self.assertEqual(result["afterDecline"]["apiCount"], 0)
        self.assertEqual(result["afterDecline"]["prompts"], 1)

        self.assertTrue(result["afterAccept"]["accepted"])
        self.assertEqual(result["afterAccept"]["call"]["path"], "/api/hubbot/jobs/77/cancel")
        self.assertEqual(result["afterAccept"]["call"]["opts"]["method"], "POST")
        # Explicit '{}' JSON body (never bodyless POST — Cloudflare chunked POST safety).
        self.assertEqual(result["afterAccept"]["call"]["opts"]["body"], "{}")
        self.assertEqual(result["afterAccept"]["statusAfter"], "cancelled")

        self.assertFalse(result["after503"]["failed503"])
        self.assertFalse(result["after503"]["errHidden"])
        self.assertIn("503", result["after503"]["errText"])
        self.assertFalse(result["after503"]["btnDisabled"])

    def test_render_jobs_dom_builds_empty_states_cards_and_filters_without_innerhtml(self) -> None:
        result = self._run(
            """
function makeEl(tag) {
 const node = {
  tagName: tag.toUpperCase(),
  className: '',
  id: '',
  type: '',
  value: '',
  placeholder: '',
  htmlFor: '',
  textContent: '',
  hidden: false,
  disabled: false,
  attrs: {},
  dataset: {},
  children: [],
  listeners: {},
  setAttribute(k, v) {
   this.attrs[k] = String(v);
   if (k.startsWith('data-')) this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v);
  },
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
  removeAttribute(k) { delete this.attrs[k]; },
  append(...kids) { for (const k of kids) if (k) this.children.push(k); },
  replaceChildren(...kids) { this.children = []; this.append(...kids); },
  addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); },
  querySelectorAll(sel) {
   const out = [];
   const walk = n => {
    for (const c of n.children || []) {
     if (sel === 'button[data-job-filter]' && c.tagName === 'BUTTON' && c.dataset.jobFilter) out.push(c);
     walk(c);
    }
   };
   walk(this);
   return out;
  },
 };
 return node;
}
globalThis.document = { createElement: tag => makeEl(tag) };
const el = (tag, cls, content) => {
 const n = makeEl(tag);
 if (cls) n.className = cls;
 if (content != null) n.textContent = text(content);
 return n;
};
const createKubaiIcon = name => {
 const svg = makeEl('svg');
 svg.attrs['data-icon'] = name;
 svg.attrs['aria-hidden'] = 'true';
 return svg;
};
const dom = {
 hubbotTabJobsCount: makeEl('span'),
 hubbotJobsRuntimePill: makeEl('span'),
 hubbotJobsCounters: makeEl('span'),
 hubbotJobsFilters: makeEl('div'),
 hubbotJobList: makeEl('div'),
};
for (const key of ['all', 'active', 'completed', 'failed_cancelled']) {
 const b = makeEl('button');
 b.setAttribute('data-job-filter', key);
 b.setAttribute('aria-pressed', key === 'all' ? 'true' : 'false');
 dom.hubbotJobsFilters.append(b);
}
const $ = id => dom[id] || null;
const collectTags = (root, tag) => {
 const out = [];
 const walk = n => {
  if (n.tagName === tag) out.push(n);
  for (const c of n.children || []) walk(c);
 };
 walk(root);
 return out;
};

// 1. Bun runtime empty state
hubBotJobsAvailable = true;
hubBotRuntimeCache = normalizeHubBotRuntime({ runtime: 'bun', rust_healthy: false });
hubBotJobsCache = [];
renderHubBotJobs();
const bunEmpty = {
 pillText: dom.hubbotJobsRuntimePill.textContent,
 pillClass: dom.hubbotJobsRuntimePill.className,
 tabCountHidden: dom.hubbotTabJobsCount.hidden,
 ctaCount: collectTags(dom.hubbotJobList, 'BUTTON').length,
 title: dom.hubbotJobList.children[0].children[0].textContent,
};

// 2. Rust healthy with 0 jobs
hubBotRuntimeCache = normalizeHubBotRuntime({ runtime: 'rust', rust_healthy: true });
renderHubBotJobs();
const rustEmpty = {
 pillText: dom.hubbotJobsRuntimePill.textContent,
 ctaCount: collectTags(dom.hubbotJobList, 'BUTTON').length,
 title: dom.hubbotJobList.children[0].children[0].textContent,
};

// 3. Populated active + completed jobs
hubBotJobsCache = [
 normalizeHubBotJob({ id: 1, title: 'Deep scan', status: 'running', kind: 'background', batch_id: 'b-1', progress_detail: 'Reading repo', steering_notes_json: '["check tests"]' }),
 normalizeHubBotJob({ id: 2, title: 'Digest', status: 'completed', kind: 'detached_turn', result_summary: 'Everything passed' }),
];
renderHubBotJobs();
const runningCard = dom.hubbotJobList.children[0];
const doneCard = dom.hubbotJobList.children[1];
const populated = {
 tabCount: dom.hubbotTabJobsCount.textContent,
 tabCountHidden: dom.hubbotTabJobsCount.hidden,
 counters: dom.hubbotJobsCounters.textContent,
 cardCount: dom.hubbotJobList.children.length,
 runningInputs: collectTags(runningCard, 'INPUT').length,
 runningButtons: collectTags(runningCard, 'BUTTON').length,
 runningInputAria: collectTags(runningCard, 'INPUT')[0].attrs['aria-label'],
 runningInputDescribedBy: collectTags(runningCard, 'INPUT')[0].attrs['aria-describedby'],
 runningAlertRole: runningCard.children[runningCard.children.length - 1].attrs['role'],
 doneInputs: collectTags(doneCard, 'INPUT').length,
 doneButtons: collectTags(doneCard, 'BUTTON').length,
};

// 4. Filter to completed only
setHubBotJobFilter('completed');
const filtered = {
 cardCount: dom.hubbotJobList.children.length,
 pressed: dom.hubbotJobsFilters.children.map(b => [b.dataset.jobFilter, b.attrs['aria-pressed']]),
};

console.log(JSON.stringify({ bunEmpty, rustEmpty, populated, filtered }));
"""
        )
        self.assertEqual(result["bunEmpty"]["pillText"], "Bun 런타임")
        self.assertIn("is-bun", result["bunEmpty"]["pillClass"])
        self.assertTrue(result["bunEmpty"]["tabCountHidden"])
        self.assertEqual(result["bunEmpty"]["ctaCount"], 1)

        self.assertEqual(result["rustEmpty"]["pillText"], "Rust 엔진 정상")
        self.assertEqual(result["rustEmpty"]["ctaCount"], 1)
        self.assertIn("백그라운드 작업이 없어요", result["rustEmpty"]["title"])

        self.assertEqual(result["populated"]["tabCount"], "1")
        self.assertFalse(result["populated"]["tabCountHidden"])
        self.assertEqual(result["populated"]["counters"], "실행 중 1 · 대기 0 · 전체 2")
        self.assertEqual(result["populated"]["cardCount"], 2)
        self.assertEqual(result["populated"]["runningInputs"], 1)
        self.assertEqual(result["populated"]["runningButtons"], 2)
        self.assertIn("중간 지시", result["populated"]["runningInputAria"])
        self.assertTrue(result["populated"]["runningInputDescribedBy"].startswith("hubbotJobErr_"))
        self.assertEqual(result["populated"]["runningAlertRole"], "alert")
        self.assertEqual(result["populated"]["doneInputs"], 0)
        self.assertEqual(result["populated"]["doneButtons"], 0)

        self.assertEqual(result["filtered"]["cardCount"], 1)
        self.assertEqual(
            result["filtered"]["pressed"],
            [["all", "false"], ["active", "false"], ["completed", "true"], ["failed_cancelled", "false"]],
        )

    def test_waiting_job_card_stays_active_with_step_progress(self) -> None:
        cards_js = (ROOT / "web" / "dashboard" / "js" / "76-messenger-job-cards.js").read_text(encoding="utf-8")
        # Strip trailing initJobCards(); call so pure helpers run under Node without full DOM.
        cards_js = cards_js.replace("initJobCards();", "")
        result = _run_node_json(
            NODE_STUBS
            + "const token = 't'; const generation = 1; const HUBBOT_ROOM_ID = 'direct:hubbot';\n"
            + self.jobs_block
            + "\n"
            + cards_js
            + """
const card = normalizeJobCard({
 id: 466,
 status: 'waiting',
 title: '5단계 목표 진행',
 request: '5단계 작업 진행',
 room_id: 'direct:hubbot',
 created_at: '2026-12-30T10:00:00Z',
 started_at: '2026-12-30T10:00:02Z',
 finished_at: null,
 progress_detail: '2단계 대기 (bot-a): 초안 확인',
 steps: [
  { title: '1단계', status: 'completed', detail: '완료' },
  { title: '2단계', status: 'pending', detail: '' },
  { title: '3단계', status: 'pending', detail: '' },
  { title: '4단계', status: 'pending', detail: '' },
  { title: '5단계', status: 'pending', detail: '' },
 ],
});
__lang = 'ko';
const ko = {
 status: card.status,
 active: isJobCardActive(card),
 statusText: jobStatusText(card),
 stepCount: jobStepCountText(card),
 now: jobNowText(card),
};
__lang = 'en';
const en = {
 statusText: jobStatusText(card),
 stepCount: jobStepCountText(card),
 now: jobNowText(card),
};
console.log(JSON.stringify({ ko, en }));
"""
        )
        self.assertEqual(result["ko"]["status"], "waiting")
        self.assertTrue(result["ko"]["active"])
        self.assertEqual(result["ko"]["statusText"], "진행 대기")
        self.assertEqual(result["ko"]["stepCount"], "5단계 중 2단계")
        self.assertEqual(result["ko"]["now"], "2단계 대기 (bot-a): 초안 확인")
        self.assertEqual(result["en"]["statusText"], "Waiting")
        self.assertEqual(result["en"]["stepCount"], "Step 2 of 5")


if __name__ == "__main__":
    unittest.main()
