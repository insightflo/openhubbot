"""Web Bot Inspector Panel, Work Step Modal & Trace Waterfall tests (Track 3).

Covers the Muse-style bot inspector surfaces in ``dashboard.html``:
1. Static HTML/CSS/JS invariants (markup placement, aria contracts, module
   wiring, CSS grid/drawer layout, zero HTML-string sinks, zero layout
   transitions, WCAG AA contrast, KO/EN parity, reduced motion).
2. Bun + linkedom behavioral tests for the column-0 pure helpers in
   ``js/33-messenger-bot-panel-trace.js`` (trace normalization, KPIs,
   formatting, work-day grouping, task ownership, work steps, bubble trace
   summary bar DOM) and ``sideChatOwningBotId`` from
   ``js/32-messenger-room-controls.js``.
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
TRACE_MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "33-messenger-bot-panel-trace.js"
ROOMS_MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
BOARD_ROUTING_MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "40-board-routing.js"
DIALOGS_CORE_MARKUP_PATH = ROOT / "web" / "dashboard" / "markup" / "10-dialogs-core.html"
BROKER_REMOTE_HUB_PATH = ROOT / "broker.remote-hub.ts"
TEMPLATE_PATH = ROOT / "web" / "dashboard" / "index.template.html"

TRACE_JS_START = "// --- Track 3: Muse-style Bot Inspector Panel, Work Step Modal, Trace Waterfall & Bubble Trace Bar (start) ---"
TRACE_JS_END = "// --- Track 3: Muse-style Bot Inspector Panel, Work Step Modal, Trace Waterfall & Bubble Trace Bar (end) ---"

FORBIDDEN_TOKENS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "state.peers",
)

TRACE_PURE_FUNCTIONS = (
    "normalizeTraceKind",
    "traceFiniteNumber",
    "normalizeTraceSteps",
    "computeTraceKpis",
    "formatTraceDuration",
    "formatTraceTokens",
    "formatTraceCost",
    "traceKindLabel",
    "humanizeTraceToolPurpose",
    "traceStepHeadline",
    "deriveTraceSplitReason",
    "findSlowestTraceStepIndex",
    "filterTraceStepsByQuery",
    "computeTraceAxisTicks",
    "classifyWorkDayBucket",
    "groupTasksByWorkDay",
    "botOwnsTask",
    "sortBotPanelWorkTasks",
    "buildWorkStepsForTask",
    "buildKtTraceSummaryBar",
    "snapshotTaskList",
    "buildBotInspectorModel",
    "botPanelTaskNumericId",
    "findLatestTraceForRoomId",
    "resolveBotPanelTraceForTask",
    "fetchBotInspectorSnapshot",
    "sideChatOwningBotId",
    "parseMarkdownChecklist",
    "renderKtmTraceDialogKpis",
    "renderKtmTraceDialog",
    "openKtmTraceDialog",
)

KPI_LABELS_KO = ("소요", "LLM", "도구", "토큰", "캐시", "비용", "오류")
KPI_LABELS_EN = ("Elapsed", "LLM", "Tools", "Tokens", "cached", "Cost", "Errors")
TRACE_LEGEND_KINDS = ("llm", "tool", "wait", "handoff", "error")


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _parse_hex(color_str: str) -> tuple[int, int, int]:
    h = color_str.strip().lstrip("#")
    if len(h) != 6:
        raise AssertionError(f"Expected 6-digit hex color, got {color_str!r}")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _contrast(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    def _lum(rgb: tuple[int, int, int]) -> float:
        def _c(v: int) -> float:
            s = v / 255.0
            return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

        return 0.2126 * _c(rgb[0]) + 0.7152 * _c(rgb[1]) + 0.0722 * _c(rgb[2])

    l1, l2 = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _parse_root_vars(rule_body: str) -> dict[str, str]:
    return {
        m.group(1)[2:]: m.group(2).strip()
        for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})(?![0-9a-fA-F])", rule_body)
    }


def _extract_top_level_function(html: str, name: str) -> str:
    lines = html.split("\n")
    starts = [
        i
        for i, line in enumerate(lines)
        if line.startswith(f"function {name}(") or line.startswith(f"async function {name}(")
    ]
    if len(starts) != 1:
        raise AssertionError(f"expected exactly one column-0 definition of {name}, found {len(starts)}")
    start = starts[0]
    end = start + 1
    while end < len(lines) and lines[end] != "}":
        end += 1
    if end >= len(lines):
        raise AssertionError(f"could not locate column-0 closing brace for {name}")
    return "\n".join(lines[start : end + 1])


def _extract_trace_module(html: str) -> str:
    start = html.index(TRACE_JS_START)
    end = html.index(TRACE_JS_END, start) + len(TRACE_JS_END)
    return html[start:end]


def _extract_trace_css(html: str) -> str:
    start = html.index("/* --- Track 3: Muse-style Bot Inspector Panel, Work Step Modal, Trace Waterfall & Side-Chat Tree --- */")
    # The hybrid bot UI module (36) ships after this block with its own motion
    # budget; stop at its marker so the bot-panel budget below stays scoped.
    end = html.index("/* --- Hybrid Bot-First UI: Cute/Clean Menu Polish --- */", start)
    return html[start:end]


def _messenger_block(html: str) -> str:
    start = html.index('<dialog id="messengerDialog"')
    end = html.index("</dialog>", start)
    return html[start:end]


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
        raise unittest.SkipTest("bun is required for bot inspector behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


def _build_trace_harness(html: str, body: str) -> str:
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for bot inspector behavior tests")
    parts = [
        f"import {{ parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
        "const page = parseHTML('<!doctype html><html><body><div id=\"host\"></div></body></html>');",
        "const document = page.document;",
        "globalThis.document = document;",
        "const t = (ko, en) => ko;",
        "const text = value => value == null ? '' : String(value);",
        "const num = value => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;",
        "const el = (tag, className, content) => { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; };",
        "const clipText = (value, max) => { const s = text(value).replace(/\\s+/g, ' ').trim(); return s.length > max ? s.slice(0, Math.max(1, max - 1)) + '…' : s; };",
        "let botPanelTraceUidSeq = 0;",
        "const $ = id => document.getElementById(id);",
        "const showToast = () => {};",
        "const ktmTraceState = { trace: null, steps: [], kpis: null, query: '', expandedIdx: -1, contextLabel: '', goal: '', splitReason: '', returnFocus: null, suppressFocusRestore: false };",
        "const peers = () => [{ id: 'bot-a', role: 'bot', alias: 'AlphaBot' }, { id: 'bot-b', role: 'bot', alias: 'BetaBot' }, { id: 'me', role: 'human', alias: 'Me' }];",
        "const isHuman = p => Boolean(p && (p.role === 'human' || p.role === 'human_user'));",
        "const displayName = id => { const p = peers().find(x => x.id === id); return p ? (p.alias || p.id) : String(id); };",
    ]
    for fn_name in TRACE_PURE_FUNCTIONS:
        parts.append(_extract_top_level_function(html, fn_name))
    parts.append(body)
    return "\n\n".join(parts)


class TopicRoomAttachmentRegressionTests(unittest.TestCase):
    """Regression contract for attaching split-out tasks to existing topic/group rooms."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.dialogs_markup = DIALOGS_CORE_MARKUP_PATH.read_text(encoding="utf-8")
        cls.board_js = BOARD_ROUTING_MODULE_PATH.read_text(encoding="utf-8")
        cls.trace_module_js = TRACE_MODULE_PATH.read_text(encoding="utf-8")
        cls.broker_ts = BROKER_REMOTE_HUB_PATH.read_text(encoding="utf-8")

    def test_split_topic_target_room_select_exists_in_core_dialogs(self) -> None:
        self.assertIn('<label for="splitTopicTargetRoom">', self.dialogs_markup)
        self.assertIn('<select id="splitTopicTargetRoom">', self.dialogs_markup)
        self.assertIn('id="splitTopicTargetRoomLbl"', self.dialogs_markup)
        self.assertIn('<option value="">새 업무 주제방 만들기</option>', self.dialogs_markup)
        self.assertLess(
            self.dialogs_markup.index('<label for="splitTopicTargetRoom">'),
            self.dialogs_markup.index('id="splitTopicScopeBar"'),
            "target-room picker must be part of the split-topic form before the context scope picker",
        )

    def test_attach_branch_posts_task_payload_with_room_id(self) -> None:
        candidates_fn = _extract_top_level_function(self.board_js, "splitTopicTargetRoomCandidates")
        self.assertIn("id.startsWith('task:')", candidates_fn)
        self.assertIn("id.startsWith('grp:')", candidates_fn)
        self.assertIn("!archived.has(id)", candidates_fn)

        truncate_fn = _extract_top_level_function(self.board_js, "truncateSplitTopicDescription")
        attach_fn = _extract_top_level_function(self.board_js, "buildSplitTopicAttachPayload")
        script = "\n\n".join(
            [
                "const text = value => value == null ? '' : String(value);",
                "const num = value => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;",
                truncate_fn,
                attach_fn,
                "const payload = buildSplitTopicAttachPayload({"
                " title: '  회의 후속 정리  ',"
                " description: '원본 맥락을 이어서 확인해 주세요.',"
                " assignees: ['bot-b', 'bot-a', 'bot-b'],"
                " targetRoomId: 'grp:ops',"
                " sourceRoomId: 'direct:bot-a',"
                " notifyBots: true,"
                " fromId: 'human-1'"
                "});",
                "console.log(JSON.stringify(payload));",
            ]
        )
        payload = _run_bun_json(script)
        self.assertEqual(payload["room_id"], "grp:ops")
        self.assertEqual(payload["source_room_id"], "direct:bot-a")
        self.assertEqual(payload["assignees"], ["bot-b", "bot-a"])
        self.assertIs(payload["dispatch"], True)

        submit_start = self.board_js.index("if ($('splitTopicForm'))")
        submit_end = self.board_js.index("$('taskForm').addEventListener", submit_start)
        submit_js = self.board_js[submit_start:submit_end]
        self.assertIn("const targetRoomId = $('splitTopicTargetRoom')", submit_js)
        attach_idx = submit_js.index("if (targetRoomId) {")
        post_idx = submit_js.index("res = await api('/api/tasks', { method: 'POST', body: JSON.stringify(payload) });")
        split_idx = submit_js.index("res = await api('/api/tasks/split-from-room', { method: 'POST', body: JSON.stringify(payload) });")
        self.assertLess(attach_idx, post_idx)
        self.assertLess(post_idx, split_idx, "existing-room attach must use POST /api/tasks instead of the split endpoint")

    def test_bot_panel_targets_hubbot_topic_and_group_rooms_with_linked_work(self) -> None:
        peer_fn = _extract_top_level_function(self.trace_module_js, "botPanelBotPeerForRoom")
        target_fn = _extract_top_level_function(self.trace_module_js, "botPanelTargetForRoom")
        script = "\n\n".join(
            [
                "const text = value => value == null ? '' : String(value);",
                "const activeRoomId = 'all';",
                "const botPeers = () => [];",
                "const peerOrHubBotById = id => ({ id, name: 'HubBot', isHubBot: true });",
                peer_fn,
                target_fn,
                "const rows = Object.fromEntries(['direct:hubbot', 'task:12', 'grp:crew', 'all'].map(roomId => [roomId, botPanelTargetForRoom(roomId) || null]));",
                "console.log(JSON.stringify(rows));",
            ]
        )
        targets = _run_bun_json(script)
        self.assertEqual(targets["direct:hubbot"]["kind"], "bot")
        self.assertEqual(targets["direct:hubbot"]["peer"]["id"], "hubbot")
        self.assertEqual(targets["task:12"], {"kind": "room", "roomId": "task:12", "peer": None})
        self.assertEqual(targets["grp:crew"], {"kind": "room", "roomId": "grp:crew", "peer": None})
        self.assertIsNone(targets["all"])

        open_fn = _extract_top_level_function(self.trace_module_js, "openKtmBotPanel")
        self.assertIn("botPanelTargetForRoom(activeRoomId)", open_fn)
        sync_fn = _extract_top_level_function(self.trace_module_js, "syncKtmBotPanelLayout")
        self.assertIn("Boolean(botPanelTargetForRoom(activeRoomId))", sync_fn)

        tasks_fn = _extract_top_level_function(self.trace_module_js, "collectRoomPanelTasks")
        self.assertIn("tk.room_id === roomId", tasks_fn)
        self.assertIn("String(tk.id) === taskId", tasks_fn)
        schedules_fn = _extract_top_level_function(self.trace_module_js, "collectRoomPanelSchedules")
        self.assertIn("s.room_id === roomId", schedules_fn)
        self.assertIn("linkedTaskIds.has(String(s.task_id || ''))", schedules_fn)
        refresh_fn = _extract_top_level_function(self.trace_module_js, "refreshKtmBotPanelData")
        self.assertIn("await ensureRoomPanelSchedulesLoaded()", refresh_fn)

    def test_ensure_task_topic_room_preserves_existing_group_or_parent_task_room(self) -> None:
        ensure_fn = _extract_top_level_function(self.broker_ts, "ensureTaskTopicRoom")
        self.assertIn('const linkedRoomId = typeof task.room_id === "string" ? task.room_id.trim() : "";', ensure_fn)
        self.assertIn('linkedRoomId.startsWith("grp:")', ensure_fn)
        self.assertIn('linkedRoomId.startsWith("task:")', ensure_fn)
        self.assertIn("if (linkedRow) return toChatRoomPublic(linkedRow);", ensure_fn)
        linked_return_idx = ensure_fn.index("if (linkedRow) return toChatRoomPublic(linkedRow);")
        rewrite_idx = ensure_fn.index('db.run("UPDATE tasks SET room_id = ?')
        self.assertLess(
            linked_return_idx,
            rewrite_idx,
            "an existing grp:* or parent task:* room link must return before task:<id> rewrite logic",
        )


class BotInspectorStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.trace_js = _extract_trace_module(cls.html)
        cls.trace_css = _extract_trace_css(cls.html)
        cls.messenger = _messenger_block(cls.html)

    def test_two_scripts_node_check_zero_forbidden_tokens(self) -> None:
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
        self.assertIn(TRACE_JS_START, self.html)
        self.assertIn(TRACE_JS_END, self.html)
        self.assertLess(self.html.index(TRACE_JS_END), self.html.rindex("})();"))

    def test_bot_panel_aside_inside_messenger_after_split_pane(self) -> None:
        # #ktmBotPanel is a plain <aside> (NOT a nested <dialog>) inside #messengerDialog,
        # placed right after #ktmSplitPane and before #ktmThreadDrawer, hidden by default.
        self.assertIn('<aside id="ktmBotPanel" class="ktm-bot-panel" hidden aria-label="Bot inspector">', self.messenger)
        self.assertNotIn('<dialog id="ktmBotPanel"', self.html)
        split_idx = self.messenger.index('<aside id="ktmSplitPane"')
        panel_idx = self.messenger.index('<aside id="ktmBotPanel"')
        thread_idx = self.messenger.index('<aside id="ktmThreadDrawer"')
        self.assertLess(split_idx, panel_idx)
        self.assertLess(panel_idx, thread_idx)

    def test_bot_panel_header_button_contract(self) -> None:
        head_start = self.html.index('<div class="ktm-head-acts">')
        head_end = self.html.index("</header>", head_start)
        head_acts = self.html[head_start:head_end]
        btn_start = head_acts.index('id="ktmBotPanelBtn"')
        btn_end = head_acts.index("</button>", btn_start)
        btn_html = head_acts[btn_start - 40 : btn_end]
        self.assertIn('aria-expanded="false"', btn_html)
        self.assertIn('aria-controls="ktmBotPanel"', btn_html)
        self.assertRegex(btn_html, r'aria-label="[^"]+"')
        self.assertIn('class="ktm-ico"', btn_html)
        self.assertIn('class="ktm-ico-duo"', btn_html)
        self.assertIn('fill="currentColor"', btn_html)
        self.assertIn('fill-opacity="0.14"', btn_html)
        self.assertIn('viewBox="0 0 24 24"', btn_html)
        self.assertIn('stroke="currentColor"', btn_html)
        self.assertNotRegex(btn_html, r'(?:fill|stroke)\s*=\s*"#[0-9a-fA-F]+"')
        self.assertIn("ktm-tab-fillet-l", btn_html)
        self.assertIn("ktm-tab-fillet-r", btn_html)

    def test_sibling_dialogs_after_messenger_with_showmodal_and_escape(self) -> None:
        m_start = self.html.index('<dialog id="messengerDialog"')
        m_end = self.html.index("</dialog>", m_start)
        step_idx = self.html.index('<dialog id="ktmWorkStepDialog"')
        trace_idx = self.html.index('<dialog id="ktmTraceDialog"')
        self.assertGreater(step_idx, m_end, "#ktmWorkStepDialog must be a sibling AFTER #messengerDialog")
        self.assertGreater(trace_idx, m_end, "#ktmTraceDialog must be a sibling AFTER #messengerDialog")

        for dialog_id, required_ids in (
            ("ktmWorkStepDialog", ("ktmWorkStepStatus", "ktmWorkStepTitle", "ktmWorkStepTraceBtn", "ktmWorkStepCloseBtn", "ktmWorkStepList", "ktmWorkStepDetail")),
            ("ktmTraceDialog", ("ktmTraceTitle", "ktmTraceCloseBtn", "ktmTraceKpis", "ktmTraceWaterfall", "ktmTraceLegend")),
        ):
            with self.subTest(dialog=dialog_id):
                dlg_start = self.html.index(f'<dialog id="{dialog_id}"')
                dlg_end = self.html.index("</dialog>", dlg_start)
                block = self.html[dlg_start:dlg_end]
                for req_id in required_ids:
                    self.assertIn(f'id="{req_id}"', block)
                self.assertIn(".showModal()", self.trace_js)
                self.assertIn(f"if ($('{dialog_id}'))", self.trace_js)
                self.assertIn(f"$('{dialog_id}').addEventListener('cancel'", self.trace_js)
                self.assertIn(f"$('{dialog_id}').addEventListener('close'", self.trace_js)

        # The removed search input must stay gone (compact header: title + close only).
        trace_dlg_start = self.html.index('<dialog id="ktmTraceDialog"')
        trace_dlg_end = self.html.index("</dialog>", trace_dlg_start)
        self.assertNotIn('id="ktmTraceSearch"', self.html[trace_dlg_start:trace_dlg_end])
        self.assertNotIn("ktmTraceSearch", self.trace_js)
        close_btn_ids = ("ktmWorkStepCloseBtn", "ktmTraceCloseBtn")
        for close_id in close_btn_ids:
            dlg_start = self.html.index(f'id="{close_id}"')
            snippet = self.html[dlg_start - 120 : dlg_start + 200]
            self.assertRegex(snippet, r'aria-label="[^"]+"', f"#{close_id} needs an aria-label")

    def test_gallery_drawer_still_first_in_messenger_cancel_listener(self) -> None:
        cancel_start = self.html.index("$('messengerDialog').addEventListener('cancel'")
        full_cancel = self.html[cancel_start : self.html.index("});", cancel_start) + 2]
        # Lightweight header popovers (도구 편집 / 참여자) dismiss first on Escape,
        # then the heavy drawers: gallery → thread → goal editor → bot panel.
        self.assertIn("ktmGalleryDrawer", full_cancel)
        self.assertIn("closeGalleryDrawer(true)", full_cancel)
        # The bot panel also closes on Escape, after the gallery/thread checks.
        self.assertIn("closeKtmBotPanel(true)", full_cancel)
        self.assertLess(
            full_cancel.index("closeGalleryDrawer(true)"),
            full_cancel.index("closeKtmBotPanel(true)"),
        )

    def test_open_dialog_calls_showmodal_before_render(self) -> None:
        # Regression: renderKtmTraceDialog() / renderKtmWorkStepDialog() exit
        # early on `!dlg.open`, so open*Dialog() must call showModal() BEFORE
        # the render call or the dialog opens blank (empty KPIs/waterfall).
        for dialog_fn, render_fn in (
            ("openKtmTraceDialog", "renderKtmTraceDialog"),
            ("openKtmWorkStepDialog", "renderKtmWorkStepDialog"),
        ):
            with self.subTest(dialog=dialog_fn):
                fn_src = _extract_top_level_function(self.html, dialog_fn)
                show_idx = fn_src.index(".showModal()")
                render_idx = fn_src.index(f"{render_fn}();")
                self.assertLess(
                    show_idx,
                    render_idx,
                    f"{dialog_fn} must call showModal() before {render_fn}() (blank-modal bug)",
                )
        # renderers must still guard on dlg.open so the ordering contract matters.
        for render_fn in ("renderKtmTraceDialog", "renderKtmWorkStepDialog"):
            with self.subTest(renderer=render_fn):
                guard_src = _extract_top_level_function(self.html, render_fn)
                self.assertIn("!dlg.open) return", guard_src)

    def test_trace_dialog_kpis_waterfall_and_legend(self) -> None:
        for label in KPI_LABELS_KO:
            with self.subTest(label_ko=label):
                self.assertIn(f"t('{label}',", self.trace_js)
        for label in KPI_LABELS_EN:
            with self.subTest(label_en=label):
                self.assertIn(f"'{label}')", self.trace_js)
        # Compact inline KPI items built in renderKtmTraceDialogKpis
        kpi_fn = _extract_top_level_function(self.html, "renderKtmTraceDialogKpis")
        for kpi_class in ("'kt-kpi-item'", "'kt-kpi-label'", "'kt-kpi-value'"):
            with self.subTest(kpi_class=kpi_class):
                self.assertIn(kpi_class, kpi_fn)
        # Compact single-line bar: cost only when non-null, errors only when > 0.
        self.assertIn("if (k.costUsd != null)", kpi_fn)
        self.assertIn("if (k.errors > 0)", kpi_fn)
        self.assertNotIn("'kt-kpi',", kpi_fn)
        # Waterfall: rows, bars, slowest pill, click-to-inspect detail, search filter
        self.assertIn("kt-trace-row", self.trace_js)
        self.assertIn("kt-trace-bar", self.trace_js)
        self.assertIn("kt-trace-slow-badge", self.trace_js)
        self.assertIn("가장 느림", self.trace_js)
        self.assertIn("kt-trace-row-detail", self.trace_js)
        self.assertIn("filterTraceStepsByQuery", self.trace_js)
        self.assertIn("tabular-nums", self.trace_css)
        legend_kinds = ", ".join(f"'{kind}'" for kind in TRACE_LEGEND_KINDS)
        self.assertIn(f"for (const kind of [{legend_kinds}])", self.trace_js)
        self.assertIn("'kt-trace-legend-dot k-' + kind", self.trace_js)


    def test_trace_intent_card_purpose_target_reason_and_detail_footer_contract(self) -> None:
        render_fn = _extract_top_level_function(self.html, "renderKtmTraceDialog")
        for token in (
            "'kt-trace-intent-card'",
            "요청 목적",
            "분해 이유",
            "traceStepHeadline(st)",
            "'kt-trace-purpose kt-trace-name'",
            "'kt-trace-target-pill'",
            "왜: ",
            "'kt-trace-detail-footer'",
            "도구 호출: ",
            "formatTraceTokens(st.tokensIn)",
        ):
            with self.subTest(render_token=token):
                self.assertIn(token, render_fn)
        for css_token in (
            ".kt-trace-intent-card{",
            ".kt-trace-intent-label{",
            ".kt-trace-target-pill{",
            ".kt-trace-reason{",
            ".kt-trace-detail-footer{",
        ):
            with self.subTest(css_token=css_token):
                self.assertIn(css_token, self.trace_css)

    def test_trace_gantt_sticky_left_column_and_fixed_modal_height(self) -> None:
        # Aligned 2-column Gantt: axis, root and step rows share one grid so
        # the time axis and every .kt-trace-track align vertically.
        self.assertIn("'kt-trace-gantt'", self.trace_js)
        self.assertIn("'kt-trace-gantt-row kt-trace-axis-row'", self.trace_js)
        self.assertIn("'kt-trace-gantt-row kt-trace-root-row'", self.trace_js)
        self.assertIn("'kt-trace-gantt-row kt-trace-row'", self.trace_js)
        self.assertIn("'kt-trace-gantt-row kt-trace-row-detail'", self.trace_js)
        self.assertIn("'kt-trace-step-label'", self.trace_js)
        self.assertIn("'kt-trace-bar-dur'", self.trace_js)
        self.assertIn("Math.max(1.5, Math.min(100 - startPct", self.trace_js)
        css = self.trace_css
        self.assertIn(".ktm-trace-dialog[open]{width:min(880px,calc(100vw - 24px));height:min(76dvh,640px);max-height:min(82dvh,680px)", css)
        self.assertIn(".ktm-trace-dialog:not([open]){display:none}", css)
        self.assertIn(".ktm-trace-waterfall{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain", css)
        self.assertIn(".ktm-trace-kpis{display:flex;flex-wrap:wrap;gap:6px 12px", css)
        self.assertIn(".kt-trace-gantt{display:flex;flex-direction:column;min-width:max(100%,500px)}", css)
        self.assertIn(".kt-trace-gantt-row{display:grid;grid-template-columns:196px minmax(0,1fr)", css)
        sticky = re.search(r"\.kt-trace-step-label\{([^}]+)\}", css)
        self.assertIsNotNone(sticky, "missing .kt-trace-step-label rule")
        assert sticky is not None
        for token in ("position:sticky", "left:0", "z-index:2", "background:var(--surface,#fff)", "border-right:1px solid var(--border-subtle)"):
            with self.subTest(sticky_token=token):
                self.assertIn(token, sticky.group(1))
        # Mobile narrows the label column to 148px.
        self.assertIn(".kt-trace-gantt-row{grid-template-columns:148px minmax(0,1fr)", css)
        self.assertIn(".ktm-trace-head .ktm-dialog-x{margin-left:auto}", css)
        self.assertNotIn(".ktm-trace-search", css)

    def test_step_modal_two_pane_and_trace_button(self) -> None:
        self.assertIn(".ktm-step-body{", self.trace_css)
        self.assertIn("grid-template-columns:minmax(190px,230px) minmax(0,1fr)", self.trace_css)
        self.assertIn("ktm-step-item", self.trace_js)
        self.assertIn("aria-current", self.trace_js)
        self.assertIn("white-space:pre-wrap", self.trace_css.replace(" ", ""))
        self.assertIn("ktm-step-trace-btn", self.trace_css)
        self.assertIn("resolveBotPanelTraceForTask", self.trace_js)

    def test_bubble_trace_bar_guard_and_placement_above_bubble_wrap(self) -> None:
        render_fn = _extract_top_level_function(self.html, "renderMessengerMain")
        guard = "if (!item.fromMe && item.raw && item.raw.trace && typeof buildKtTraceSummaryBar === 'function')"
        self.assertIn(guard, render_fn)
        guard_idx = render_fn.index(guard)
        wrap_idx = render_fn.index("wrap.append(bubble,meta,acts);")
        self.assertLess(guard_idx, wrap_idx, "trace bar must render above .kt-bubble-wrap inside .kt-col")
        col_append_idx = render_fn.index("col.append(traceBarWrap);")
        bubble_append_idx = render_fn.index("col.append(wrap);")
        self.assertLess(col_append_idx, bubble_append_idx)
        # Toggle + open button + expandable steps list (zero innerHTML by global test).
        self.assertIn("'kt-trace-toggle'", self.trace_js)
        self.assertIn("'kt-trace-open-btn'", self.trace_js)
        self.assertIn("트레이스", self.trace_js)
        self.assertIn("kt-trace-steps", self.trace_css)

    def test_trace_bar_absolute_scoped_to_waterfall_track(self) -> None:
        # Regression: the waterfall Gantt bar rules must be scoped to
        # `.kt-trace-track > .kt-trace-bar` so `position:absolute` never leaks
        # into the inline chat message trace pill (`.kt-trace-bar`).
        css = self.trace_css
        self.assertIn(".kt-trace-track > .kt-trace-bar{position:absolute;top:1px;bottom:1px", css)
        # No unscoped `.kt-trace-bar` rule may set position:absolute.
        unscoped = re.findall(r"(?m)^\s*\.kt-trace-bar\{[^}]*\}", css)
        self.assertTrue(unscoped, "expected an inline `.kt-trace-bar` rule")
        for rule in unscoped:
            self.assertNotIn("position:absolute", rule, f"unscoped rule leaks absolute positioning: {rule}")
        self.assertIn(".kt-trace-bar{position:static;display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0;margin:2px 0 4px}", css)

    def test_bot_panel_api_fetch_and_fail_soft_fallback(self) -> None:
        self.assertIn("'/api/peers/' + encodeURIComponent(text(peerId)) + '/inspector'", self.trace_js)
        self.assertIn("buildBotInspectorModel(peer.id, null)", self.trace_js)
        self.assertIn("collectBotPanelSchedules", self.trace_js)
        self.assertIn("collectBotPanelApprovals", self.trace_js)
        self.assertIn("collectBotPanelLedger", self.trace_js)
        self.assertIn("catch {}", self.trace_js)

    def test_bot_panel_tabs_and_work_day_lists(self) -> None:
        tabs_fn = _extract_top_level_function(self.html, "botPanelTabDefs")
        for tab_label in ("작업·예약", "승인·확인", "원장·메모"):
            with self.subTest(tab=tab_label):
                self.assertIn(tab_label, tabs_fn)
        for tab_en in ("Work", "Approvals", "Ledger"):
            with self.subTest(tab_en=tab_en):
                self.assertIn(f"'{tab_en}'", tabs_fn)
        self.assertRegex(self.trace_js, r"setAttribute\(['\"]role['\"],\s*['\"]tablist['\"]\)")
        self.assertIn("role", self.trace_js)
        work_fn = _extract_top_level_function(self.html, "renderBotPanelWorkTab")
        for day_label in ("오늘", "어제", "이전"):
            with self.subTest(day=day_label):
                self.assertIn(f"'{day_label}'", work_fn)
        for day_en in ("Today", "Yesterday", "Earlier"):
            with self.subTest(day_en=day_en):
                self.assertIn(f"'{day_en}'", work_fn)
        self.assertIn("ktm-bp-sched-all", work_fn)
        self.assertIn("예약된 작업 모두 보기", work_fn)
        self.assertIn("setScheduleMode(true)", self.trace_js)
        self.assertIn("openKtmWorkStepDialog", self.trace_js)

    def test_bot_panel_css_grid_drawer_and_motion_budget(self) -> None:
        css = self.trace_css
        self.assertNotIn("width:min(1360px,calc(100vw - 28px))", css)
        self.assertNotIn("minmax(280px,330px)", css)
        self.assertIn("#ktmBotPanel{position:absolute;top:0;right:0;bottom:0;width:min(380px,92%);z-index:31", css)
        self.assertIn("#ktmBotPanel{width:100%", css)
        self.assertIn(".ktm-step-dialog[open]{width:min(880px,calc(100vw - 28px));height:min(76dvh,640px);max-height:min(86dvh,780px)", css)
        self.assertIn(".ktm-step-dialog:not([open]){display:none}", css)
        # Zero non-none transitions in the new stylesheet (budget: <= 180ms).
        self.assertEqual(0, len(re.findall(r"transition\s*:\s*(?!none\b)", css)), "new bot panel CSS must declare zero non-none transitions")
        self.assertIn("@media (prefers-reduced-motion:reduce){", css)
        # :hover rules only inside @media (hover:hover)
        hover_media = re.search(r"@media \(hover:hover\)\{([\s\S]*?)\n\}", css)
        self.assertIsNotNone(hover_media)
        outside = css.replace(hover_media.group(1), "") if hover_media else css
        self.assertNotRegex(outside, r":hover\s*\{")
        self.assertIn("@media (hover:hover){", css)

    def test_module_wiring_include_order_and_line_cap(self) -> None:
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        css_30 = template.index("<!-- @include styles/30-post-v080.css -->")
        css_35 = template.index("<!-- @include styles/35-bot-panel-trace.css -->")
        self.assertLess(css_30, css_35)
        js_32 = template.index("<!-- @include js/32-messenger-room-controls.js -->")
        js_33 = template.index("<!-- @include js/33-messenger-bot-panel-trace.js -->")
        self.assertLess(js_32, js_33)
        for module_path in (TRACE_MODULE_PATH, ROOMS_MODULE_PATH):
            with self.subTest(module=module_path.name):
                data = module_path.read_bytes()
                self.assertTrue(data)
                self.assertLess(data.count(b"\n"), 2500, f"{module_path.name} exceeds the 2500-line cap")
                self.assertTrue(data.endswith(b"\n"), f"{module_path.name} must end with a newline")
        self.assertIn("35-bot-panel-trace.css", template)
        self.assertIn(".ktm-bot-panel", self.html)
        self.assertIn("33-messenger-bot-panel-trace.js", template)

    def test_ko_en_parity_and_zero_hangul_in_en(self) -> None:
        pairs = re.findall(r"\bt\('((?:[^'\\\n]|\\.)*)'\s*,\s*'((?:[^'\\\n]|\\.)*)'\)", self.trace_js)
        self.assertGreaterEqual(len(pairs), 40, "expected a substantial bilingual surface in the trace module")
        hangul = re.compile(r"[\uac00-\ud7af]")
        for ko, en in pairs:
            with self.subTest(ko=ko[:32]):
                self.assertTrue(ko.strip(), f"empty KO literal for EN {en!r}")
                self.assertTrue(en.strip(), f"empty EN literal for KO {ko!r}")
                self.assertIsNone(hangul.search(en), f"Hangul leaked into EN literal: {en!r}")
        # Sidebar side-chat tree labels are bilingual too.
        rooms_js = ROOMS_MODULE_PATH.read_text(encoding="utf-8")
        for ko, en in (
            ("'사이드 채팅 ' + children.length + '건'", "children.length + ' side chats'"),
            ("'에 새 사이드 채팅(업무 주제방) 만들기'", "'Create a new side chat (task topic room) with ' + directEntry.cfg.name"),
        ):
            with self.subTest(sidechat_label=ko):
                self.assertIn(ko, rooms_js)
                self.assertIn(en, rooms_js)

    def test_mutual_exclusion_with_split_pane_and_default_hidden(self) -> None:
        split_fn = _extract_top_level_function(self.html, "syncSplitPaneLayout")
        self.assertIn("closeKtmBotPanel", split_fn)
        open_fn = _extract_top_level_function(self.html, "openKtmBotPanel")
        self.assertIn("setMessengerSplitMode('off', true)", open_fn)
        self.assertIn('pane.hidden = !isActive', split_fn)
        self.assertIn('hidden aria-label="Bot inspector"', self.messenger)
        sync_fn = _extract_top_level_function(self.html, "syncKtmBotPanelLayout")
        self.assertIn("classList.toggle('bot-panel-open', isActive)", sync_fn)

    def test_sidebar_sidechat_tree_contract(self) -> None:
        rooms_js = ROOMS_MODULE_PATH.read_text(encoding="utf-8")
        # Preserve the hide-completed literals and signature tokens.
        self.assertIn("const hiddenCompletedTaskRooms = taskItemsAll.filter", rooms_js)
        self.assertIn("if (taskItems.length || hiddenCompletedTaskRooms.length) {", rooms_js)
        for token in (
            "hiddenTaskRoomPrefs.hidden_room_ids.length",
            "hiddenTaskRoomPrefs.hidden_room_ids.join(',')",
            "hiddenTaskRoomPrefs.auto_hide_completed",
        ):
            with self.subTest(sig_token=token):
                self.assertIn(token, rooms_js)
        # All hidden-filtered taskItems stay in the task section; side-chat nesting is intentionally disabled.
        # (showHiddenRooms ON reveals hidden rooms inline muted with restore actions; OFF keeps the hide filter.)
        self.assertIn(
            "const taskItems = showHiddenRooms\n"
            "  ? taskItemsAll.map(e => isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task) ? { ...e, sidebarMuted: true } : e)\n"
            "  : taskItemsAll.filter(e => !isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task));",
            rooms_js,
        )
        self.assertIn("const standaloneTaskItems = taskItems;", rooms_js)
        self.assertNotIn("sideChatNestedTaskRoomIds.add(", rooms_js)
        self.assertNotIn("sideChatNestedTaskEntries.push(", rooms_js)
        self.assertIn("for (const e of standaloneTaskItems) renderRoomRow(e);", rooms_js)
        self.assertIn("buildSideChatBranchForDirect", rooms_js)
        self.assertIn("sideChatOwningBotId", rooms_js)
        self.assertIn("ktm-sidechat-branch", rooms_js)
        self.assertIn("ktm-sidechat-add-btn", rooms_js)
        self.assertIn("openSplitTopicDialog({ roomId: directEntry.cfg.id, triggerEl: addBtn })", rooms_js)
        self.assertIn("isMobileViewport()", rooms_js)

    def test_command_palette_bot_inspector_action(self) -> None:
        palette_js = (ROOT / "web" / "dashboard" / "js" / "25-command-palette-shortcuts.js").read_text(encoding="utf-8")
        self.assertIn("'act:toggle-bot-panel'", palette_js)
        self.assertIn("toggleKtmBotPanel", palette_js)
        self.assertIn("봇 인스펙터 패널", palette_js)
        self.assertIn("Bot Inspector Panel", palette_js)

    def test_wcag_aa_contrast_both_themes(self) -> None:
        m_dark = re.search(r":root\{([^}]+)\}", self.html)
        m_light = re.search(r':root\[data-theme="light"\]\{([^}]+)\}', self.html)
        self.assertIsNotNone(m_dark)
        self.assertIsNotNone(m_light)
        assert m_dark is not None and m_light is not None
        dark = _parse_root_vars(m_dark.group(1))
        light = _parse_root_vars(m_light.group(1))
        self.assertTrue(dark and light)

        pairs = [
            (".ktm-bp-name/.ktm-bp-row-title", "text", "panel"),
            (".ktm-bp-status/.ktm-bp-row-sub", "muted", "panel"),
            (".kt-kpi-value", "text", "panel-2"),
            (".kt-kpi-label", "muted", "panel-2"),
            (".ktm-step-detail h3", "text", "dialog-bg"),
            (".kt-step-summary", "soft", "dialog-bg"),
            (".kt-trace-legend-item", "muted", "panel"),
            (".ktm-sidechat-toggle", "muted", "panel"),
        ]
        for theme_name, vmap in (("dark", dark), ("light", light)):
            for label, fg_var, bg_var in pairs:
                with self.subTest(theme=theme_name, pair=label):
                    fg = _parse_hex(vmap[fg_var])
                    bg = _parse_hex(vmap[bg_var])
                    self.assertGreaterEqual(
                        _contrast(fg, bg),
                        4.5,
                        f"{theme_name} {label} contrast {_contrast(fg, bg):.2f}:1 < 4.5:1",
                    )


class BotInspectorBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_normalize_trace_steps_kinds_and_sequential_fallback(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const steps = normalizeTraceSteps({
  steps: [
    { kind: 'llm', name: 'plan', summary: '모델 계획 수립', tokens_in: 1200, tokens_out: 300, cost_usd: 0.01 },
    { kind: 'tool_call', name: 'search', dur_ms: 420 },
    { kind: 'wait', name: 'idle', start_ms: 900, end_ms: 1500 },
    { kind: 'handoff', name: 'delegate', start_ms: 1500, dur_ms: 200 },
    { type: 'failed', name: 'boom', error: 'boom' },
    { kind: '', name: 'ignored' },
  ],
});
console.log(JSON.stringify({ steps }));
""",
        )
        steps = _run_bun_json(script)["steps"]
        self.assertEqual(len(steps), 5)
        self.assertEqual([s["kind"] for s in steps], ["llm", "tool", "wait", "handoff", "error"])
        self.assertEqual(steps[0]["tokensIn"], 1200)
        self.assertEqual(steps[0]["costUsd"], 0.01)
        self.assertEqual(steps[1]["startMs"], 100)
        self.assertEqual(steps[1]["durMs"], 420)
        self.assertEqual(steps[2]["startMs"], 900)
        self.assertEqual(steps[2]["durMs"], 600)
        self.assertEqual(steps[3]["startMs"], 1500)
        self.assertEqual(steps[4]["error"], "boom")
        empty = _run_bun_json(
            _build_trace_harness(self.html, "console.log(JSON.stringify({ n: normalizeTraceSteps(null).length, arr: normalizeTraceSteps([{kind:'llm'}]).length }));")
        )
        self.assertEqual(empty["n"], 0)
        self.assertEqual(empty["arr"], 1)

    def test_compute_trace_kpis_counts_costs_and_totals(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const trace = {
  total_ms: 2600,
  cost_usd: 0.05,
  tokens_in: 4000,
  tokens_out: 1000,
  cached_in: 1500,
  steps: [
    { kind: 'llm', name: 'a', start_ms: 0, dur_ms: 800, tokens_in: 1000, tokens_out: 400, cached_in: 500, cost_usd: 0.01 },
    { kind: 'llm', name: 'b', start_ms: 800, dur_ms: 400, tokens_in: 3000, tokens_out: 600, cached_in: 1000, cost_usd: 0.02 },
    { kind: 'tool', name: 'c', start_ms: 1200, dur_ms: 300 },
    { kind: 'tool', name: 'd', start_ms: 1500, dur_ms: 200 },
    { kind: 'error', name: 'e', start_ms: 1700, dur_ms: 100, error: 'x' },
  ],
};
const kpis = computeTraceKpis(normalizeTraceSteps(trace), trace);
console.log(JSON.stringify({ kpis }));
""",
        )
        kpis = _run_bun_json(script)["kpis"]
        self.assertEqual(kpis["totalMs"], 2600)
        self.assertEqual(kpis["costUsd"], 0.05)
        self.assertEqual(kpis["tokensIn"], 4000)
        self.assertEqual(kpis["tokensOut"], 1000)
        self.assertEqual(kpis["cachedIn"], 1500)
        self.assertEqual(kpis["llmCalls"], 2)
        self.assertEqual(kpis["toolCalls"], 2)
        self.assertEqual(kpis["errors"], 1)

    def test_canonical_broker_payload_task_steps_and_trace(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const brokerTrace = {
  llm_calls: 2,
  tool_calls: 3,
  error_count: 1,
  input_tokens: 1000,
  output_tokens: 240,
  total_tokens: 1240,
  cached_tokens: 300,
  spans: [
    { id: 'sp1', kind: 'tool', label: 'run_cmd', start_ms: 0, duration_ms: 420, status: 'error', summary: 'boom', detail: 'exit 1' },
    { id: 'sp2', kind: 'llm', label: 'plan', start_ms: 420, duration_ms: 380, input_tokens: 900, output_tokens: 200, cached_tokens: 100 },
  ],
};
const pool = [
  { room_id: 'task:41', sent_at: '2026-02-01T00:00:00Z', trace: { steps: [{ kind: 'llm', name: 'stale' }] } },
  { room_id: 'task:42', sent_at: '2026-02-02T00:00:00Z', trace: brokerTrace },
];
const messengerMessagePool = () => pool;
const brokerTask = {
  id: 'task:42',
  task_id: 42,
  summary: '배포 리포트 초안 작성',
  status: 'in_progress',
  steps: [
    { id: 's1', label: '자료 수집', status: 'done', summary: '문서 3편 확보', detail: '경쟁사 노트 정리 완료' },
    { id: 's2', label: '명령 실행', status: 'error', summary: 'run_cmd 실패', detail: 'exit 1' },
    { id: 's3', name: '리포트 초안', status: 'todo' },
  ],
};
const workSteps = buildWorkStepsForTask(brokerTask);
const resolved = resolveBotPanelTraceForTask(brokerTask);
const traceSteps = normalizeTraceSteps(resolved);
const kpis = computeTraceKpis(traceSteps, resolved);
const derived = computeTraceKpis(traceSteps, null);
console.log(JSON.stringify({
  workSteps,
  resolvedIsBrokerTrace: resolved === brokerTrace,
  stringIdOnly: resolveBotPanelTraceForTask({ id: 'task:41' }) === pool[0].trace,
  taskIdOnly: resolveBotPanelTraceForTask({ task_id: 41 }) === pool[0].trace,
  numericIdOnly: resolveBotPanelTraceForTask({ id: 42 }) === brokerTrace,
  numericIdValue: botPanelTaskNumericId(brokerTask),
  traceSteps,
  kpis,
  derived,
  summaryOnly: buildWorkStepsForTask({ id: 'task:43', task_id: 43, summary: '요약만 있는 작업', status: 'in_progress' }),
}));
""",
        )
        res = _run_bun_json(script)
        # Broker steps map directly (no placeholder synthesis): ids, labels
        # (label with name fallback), status, summary and detail survive, and
        # status drives the step state dot.
        ws = res["workSteps"]
        self.assertEqual(len(ws), 3)
        self.assertEqual(ws[0]["id"], "s1")
        self.assertEqual(ws[0]["label"], "자료 수집")
        self.assertEqual(ws[0]["status"], "done")
        self.assertEqual(ws[0]["state"], "done")
        self.assertEqual(ws[0]["summary"], "문서 3편 확보")
        self.assertEqual(ws[0]["detail"], "경쟁사 노트 정리 완료")
        self.assertEqual(ws[1]["status"], "error")
        self.assertEqual(ws[1]["state"], "error")
        self.assertEqual(ws[2]["label"], "리포트 초안")
        self.assertEqual(ws[2]["state"], "todo")
        # task.task_id / string task.id ('task:42') resolve the room trace.
        self.assertTrue(res["resolvedIsBrokerTrace"])
        self.assertTrue(res["stringIdOnly"])
        self.assertTrue(res["taskIdOnly"])
        self.assertTrue(res["numericIdOnly"])
        self.assertEqual(res["numericIdValue"], 42)
        # Spans keep label and status through normalization.
        ts = res["traceSteps"]
        self.assertEqual(ts[0]["kind"], "tool")
        self.assertEqual(ts[0]["name"], "run_cmd")
        self.assertEqual(ts[0]["status"], "error")
        self.assertEqual(ts[0]["startMs"], 0)
        self.assertEqual(ts[0]["durMs"], 420)
        self.assertEqual(ts[0]["summary"], "boom")
        self.assertEqual(ts[1]["status"], "ok")
        # KPIs prefer finite top-level llm_calls / tool_calls / error_count.
        k = res["kpis"]
        self.assertEqual(k["llmCalls"], 2)
        self.assertEqual(k["toolCalls"], 3)
        self.assertEqual(k["errors"], 1)
        self.assertEqual(k["tokensIn"], 1000)
        self.assertEqual(k["tokensOut"], 240)
        self.assertEqual(k["cachedIn"], 300)
        self.assertEqual(k["totalTokens"], 1240)
        self.assertEqual(k["totalMs"], 800)
        # Deriving from steps alone, a failed tool span (status='error') still
        # counts as an error.
        d = res["derived"]
        self.assertEqual(d["llmCalls"], 1)
        self.assertEqual(d["toolCalls"], 1)
        self.assertEqual(d["errors"], 1)
        # task.summary feeds the synthesized fallback when steps are absent.
        so = res["summaryOnly"]
        self.assertTrue(any(s["state"] == "running" and s["detail"] == "요약만 있는 작업" for s in so))
        # Waterfall rows paint status==='error' spans in the error tone and
        # tag the expanded detail meta as failed.
        waterfall_fn = _extract_top_level_function(self.html, "renderKtmTraceDialog")
        self.assertIn("(st.status === 'error' ? ' k-error' : '')", waterfall_fn)
        self.assertIn("if (st.status === 'error') metaBits.push(traceKindLabel('error'));", waterfall_fn)

    def test_main_broker_contract_work_groups_spans_and_tokens(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const botPeers = () => peers().filter(p => p.role === 'bot');
const peerLabel = p => p.alias || p.id;
const online = () => true;
const peerDegraded = () => false;
const peerActivity = () => null;
const snapshot = {
  work_groups: {
    today: [{ id: 11, title: 'today task' }],
    yesterday: [{ id: 12, title: 'yesterday task' }],
    earlier: [{ id: 13, title: 'earlier task' }],
  },
  shared_states: [{ id: 21, topic: 'launch', status: 'active' }],
};
const model = buildBotInspectorModel('bot-a', snapshot);
const fallback = buildBotInspectorModel('bot-a', {
  tasks: [{ id: 14, title: 'fallback task', updated_at: new Date().toISOString() }],
  shared_states: [{ id: 24, topic: 'fallback ledger', status: 'active' }],
});
const spanTrace = {
  total_ms: 900,
  input_tokens: 1200,
  output_tokens: 300,
  cached_tokens: 450,
  total_tokens: 1500,
  spans: [
    { kind: 'llm', name: 'plan', dur_ms: 500, input_tokens: 700, output_tokens: 200, cached_tokens: 100 },
    { kind: 'tool', name: 'legacy', dur_ms: 200, tokens_in: 500, tokens_out: 100, cached_in: 40 },
    { kind: 'tool', name: 'legacy-cache', dur_ms: 100, cached_input_tokens: 60 },
  ],
};
const steps = normalizeTraceSteps(spanTrace);
const kpis = computeTraceKpis(steps, spanTrace);
const embeddedTrace = { spans: [{ kind: 'llm', name: 'embedded', input_tokens: 5 }] };
const resolved = resolveBotPanelTraceForTask({ id: 99, trace: embeddedTrace });
let response = null;
const api = async () => response;
response = { work_groups: { today: [] } };
const acceptedWorkGroups = await fetchBotInspectorSnapshot('bot-a');
response = { shared_states: [{ id: 22 }] };
const acceptedSharedStates = await fetchBotInspectorSnapshot('bot-a');
console.log(JSON.stringify({
  workToday: model.tasks.today.map(tk => tk.id),
  workYesterday: model.tasks.yesterday.map(tk => tk.id),
  workEarlier: model.tasks.older.map(tk => tk.id),
  ledgerIds: model.ledger.map(row => row.id),
  fallbackToday: fallback.tasks.today.map(tk => tk.id),
  fallbackLedgerIds: fallback.ledger.map(row => row.id),
  spansLength: steps.length,
  spanTokens: steps.map(st => [st.tokensIn, st.tokensOut, st.cachedIn]),
  kpiTokens: [kpis.tokensIn, kpis.tokensOut, kpis.cachedIn, kpis.totalTokens],
  kpiTotalMs: kpis.totalMs,
  resolvedSame: resolved === embeddedTrace,
  resolvedSteps: normalizeTraceSteps(resolved).length,
  fetchAcceptsWorkGroups: Boolean(acceptedWorkGroups && acceptedWorkGroups.work_groups),
  fetchAcceptsSharedStates: Boolean(acceptedSharedStates && Array.isArray(acceptedSharedStates.shared_states)),
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["workToday"], [11])
        self.assertEqual(res["workYesterday"], [12])
        self.assertEqual(res["workEarlier"], [13])
        self.assertEqual(res["ledgerIds"], [21])
        self.assertEqual(res["fallbackToday"], [14])
        self.assertEqual(res["fallbackLedgerIds"], [24])
        self.assertEqual(res["spansLength"], 3)
        self.assertEqual(
            res["spanTokens"],
            [[700, 200, 100], [500, 100, 40], [None, None, 60]],
        )
        self.assertEqual(res["kpiTokens"], [1200, 300, 450, 1500])
        self.assertEqual(res["kpiTotalMs"], 900)
        self.assertTrue(res["resolvedSame"])
        self.assertEqual(res["resolvedSteps"], 1)
        self.assertTrue(res["fetchAcceptsWorkGroups"])
        self.assertTrue(res["fetchAcceptsSharedStates"])


    def test_trace_intent_card_and_purpose_rows_dom(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const host = document.getElementById('host');
const dlg = document.createElement('dialog');
dlg.id = 'ktmTraceDialog';
dlg.showModal = function() { this.open = true; };
dlg.close = function() { this.open = false; };
const closeBtn = document.createElement('button');
closeBtn.id = 'ktmTraceCloseBtn';
closeBtn.focus = () => {};
const kpis = document.createElement('div');
kpis.id = 'ktmTraceKpis';
const waterfall = document.createElement('div');
waterfall.id = 'ktmTraceWaterfall';
const legend = document.createElement('div');
legend.id = 'ktmTraceLegend';
dlg.append(closeBtn, kpis, waterfall, legend);
host.append(dlg);
const trace = {
  goal: '주간 운영 보고서를 대신 작성해줘',
  duration_ms: 1200,
  spans: [
    {
      kind: 'tool', label: 'create_and_assign_task', start_ms: 10, duration_ms: 420, status: 'ok',
      summary: 'task created', input_tokens: 120, output_tokens: 30, cached_tokens: 12,
      purpose: '하위 업무 생성·배정', reason: '긴 보고서를 나눠야 해서',
      target_peer: 'BetaBot', subtask_title: '운영 보고서 초안',
    },
  ],
};
openKtmTraceDialog(trace, { contextLabel: 'HubBot' }, closeBtn);
ktmTraceState.expandedIdx = 0;
renderKtmTraceDialog();
const card = waterfall.querySelector('.kt-trace-intent-card');
const row = waterfall.querySelector('.kt-trace-row');
const main = row ? row.querySelector('.kt-trace-label-main') : null;
const purpose = row ? row.querySelector('.kt-trace-purpose') : null;
const target = row ? row.querySelector('.kt-trace-target-pill') : null;
const reason = row ? row.querySelector('.kt-trace-reason') : null;
const footer = waterfall.querySelector('.kt-trace-detail-footer');
console.log(JSON.stringify({
  dialogOpen: Boolean(dlg.open),
  cardText: card ? card.textContent : '',
  mainText: main ? main.textContent : '',
  purposeText: purpose ? purpose.textContent : '',
  targetText: target ? target.textContent : '',
  reasonText: reason ? reason.textContent : '',
  footerText: footer ? footer.textContent : '',
  ariaLabel: row ? row.getAttribute('aria-label') : '',
}));
""",
        )
        res = _run_bun_json(script)
        self.assertTrue(res["dialogOpen"])
        self.assertIn("주간 운영 보고서를 대신 작성해줘", res["cardText"])
        self.assertIn("요청 목적", res["cardText"])
        self.assertIn("분해 이유", res["cardText"])
        self.assertIn("1개 하위 업무 생성", res["cardText"])
        self.assertIn("BetaBot에 위임", res["cardText"])
        self.assertIn("하위 업무 생성·배정", res["purposeText"])
        self.assertIn("운영 보고서 초안", res["purposeText"])
        self.assertEqual(res["targetText"], "→ BetaBot")
        self.assertTrue(res["reasonText"].startswith("왜:"))
        self.assertIn("긴 보고서를 나눠야 해서", res["reasonText"])
        self.assertNotIn("create_and_assign_task", res["mainText"])
        self.assertIn("BetaBot", res["ariaLabel"])
        self.assertIn("도구 호출: create_and_assign_task", res["footerText"])
        self.assertIn("시작 10ms", res["footerText"])
        self.assertIn("입력 120", res["footerText"])
        self.assertIn("출력 30", res["footerText"])
        self.assertIn("캐시 12", res["footerText"])

    def test_trace_step_enrichment_and_legacy_tool_humanization(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const enriched = normalizeTraceSteps({
  goal: '목표',
  split_reason: '명시된 분해 이유',
  spans: [{ kind: 'tool', label: 'send_message_to_bot', purpose: '봇에게 메시지 전달', reason: '진행 상황 확인', target_peer: 'BetaBot', subtask_title: '상태 보고', summary: 'sent' }],
})[0];
const legacySteps = normalizeTraceSteps({ spans: [
  { kind: 'tool', label: 'create_and_assign_task', summary: 'legacy result' },
  { kind: 'tool', label: 'custom_runner_tool', summary: 'legacy result' },
] });
console.log(JSON.stringify({
  purpose: enriched.purpose,
  reason: enriched.reason,
  targetPeer: enriched.targetPeer,
  subtaskTitle: enriched.subtaskTitle,
  traceGoal: enriched.traceGoal,
  traceSplitReason: enriched.traceSplitReason,
  enrichedHeadline: traceStepHeadline(enriched),
  knownLegacy: traceStepHeadline(legacySteps[0]),
  unknownLegacy: traceStepHeadline(legacySteps[1]),
  directUnknown: humanizeTraceToolPurpose('custom_runner_tool', 'fallback summary'),
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["purpose"], "봇에게 메시지 전달")
        self.assertEqual(res["reason"], "진행 상황 확인")
        self.assertEqual(res["targetPeer"], "BetaBot")
        self.assertEqual(res["subtaskTitle"], "상태 보고")
        self.assertEqual(res["traceGoal"], "목표")
        self.assertEqual(res["traceSplitReason"], "명시된 분해 이유")
        self.assertIn("봇에게 메시지 전달", res["enrichedHeadline"])
        self.assertIn("상태 보고", res["enrichedHeadline"])
        self.assertEqual(res["knownLegacy"], "하위 업무 생성·배정")
        self.assertTrue(res["unknownLegacy"].startswith("도구 실행: "))
        self.assertIn("custom runner tool", res["unknownLegacy"])
        self.assertNotIn("custom_runner_tool", res["unknownLegacy"])
        self.assertNotIn("custom_runner_tool", res["directUnknown"])

    def test_broker_inspector_trace_purpose_passthrough(self) -> None:
        inspector_path = json.dumps(str(ROOT / "broker" / "inspector.ts"))
        script = f"""
import {{ sanitizeTracePayload }} from {inspector_path};
const payload = sanitizeTracePayload({{
  goal: '사용자 요청 목적',
  split_reason: '2개 작업으로 분해',
  spans: [{{
    id: 's1', kind: 'tool', label: 'create_and_assign_task', start_ms: 1, duration_ms: 2,
    status: 'ok', summary: 'done', purpose: '하위 업무 생성·배정', reason: '보고서 작성 필요',
    target_peer: 'BetaBot', subtask_title: '운영 보고서 초안',
  }}],
}});
console.log(JSON.stringify(payload));
"""
        res = _run_bun_json(script)
        self.assertEqual(res["goal"], "사용자 요청 목적")
        self.assertEqual(res["split_reason"], "2개 작업으로 분해")
        span = res["spans"][0]
        self.assertEqual(span["purpose"], "하위 업무 생성·배정")
        self.assertEqual(span["reason"], "보고서 작성 필요")
        self.assertEqual(span["target_peer"], "BetaBot")
        self.assertEqual(span["subtask_title"], "운영 보고서 초안")

    def test_find_slowest_query_filter_and_axis_ticks(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const steps = normalizeTraceSteps({
  steps: [
    { kind: 'llm', name: 'alpha plan', dur_ms: 300 },
    { kind: 'tool', name: 'beta search', summary: 'docs lookup', dur_ms: 900 },
    { kind: 'wait', name: 'gamma idle', dur_ms: 200 },
  ],
});
const slowest = findSlowestTraceStepIndex(steps);
const allIdx = filterTraceStepsByQuery(steps, '');
const betaIdx = filterTraceStepsByQuery(steps, 'BETA');
const noneIdx = filterTraceStepsByQuery(steps, 'zzz');
const kpis = computeTraceKpis(steps, null);
const ticks = computeTraceAxisTicks(kpis.totalMs);
console.log(JSON.stringify({ slowest, allIdx, betaIdx, noneIdx, ticks }));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["slowest"], 1)
        self.assertEqual(res["allIdx"], [0, 1, 2])
        self.assertEqual(res["betaIdx"], [1])
        self.assertEqual(res["noneIdx"], [])
        self.assertEqual(len(res["ticks"]), 5)
        self.assertEqual(res["ticks"][0]["pct"], 0)
        self.assertEqual(res["ticks"][4]["pct"], 100)
        self.assertEqual(res["ticks"][0]["label"], "0")

    def test_format_helpers(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
console.log(JSON.stringify({
  d830: formatTraceDuration(830),
  d2400: formatTraceDuration(2400),
  d63000: formatTraceDuration(63000),
  dnull: formatTraceDuration(null),
  t999: formatTraceTokens(999),
  t1500: formatTraceTokens(1500),
  t2500000: formatTraceTokens(2500000),
  tnull: formatTraceTokens(null),
  c0: formatTraceCost(0),
  c004: formatTraceCost(0.004),
  c123: formatTraceCost(1.23),
  cnull: formatTraceCost(null),
  kllm: traceKindLabel('llm'),
  ktool: traceKindLabel('tool'),
  kwait: traceKindLabel('wait'),
  khandoff: traceKindLabel('handoff'),
  kerror: traceKindLabel('error'),
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["d830"], "830ms")
        self.assertEqual(res["d2400"], "2.4초")
        self.assertEqual(res["d63000"], "1분 3초")
        self.assertEqual(res["dnull"], "—")
        self.assertEqual(res["t999"], "999")
        self.assertEqual(res["t1500"], "1.5k")
        self.assertEqual(res["t2500000"], "2.5M")
        self.assertEqual(res["tnull"], "—")
        self.assertEqual(res["c0"], "$0")
        self.assertEqual(res["c004"], "$0.0040")
        self.assertEqual(res["c123"], "$1.23")
        self.assertEqual(res["cnull"], "—")
        self.assertEqual(res["kllm"], "모델 호출")
        self.assertEqual(res["ktool"], "도구 호출")
        self.assertEqual(res["kwait"], "대기")
        self.assertEqual(res["khandoff"], "인계")
        self.assertEqual(res["kerror"], "실패")

    def test_classify_work_day_grouping_and_task_ownership(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const now = Date.parse('2026-06-15T12:00:00Z');
const tasks = [
  { id: 1, title: 'today', updated_at: '2026-06-15T09:00:00Z', assignees: ['bot-a'] },
  { id: 2, title: 'yesterday', updated_at: '2026-06-14T09:00:00Z', assignees: ['bot-a'] },
  { id: 3, title: 'older', updated_at: '2026-06-01T09:00:00Z', assignees: ['bot-a'] },
  { id: 4, title: 'multi', updated_at: '2026-06-15T09:00:00Z', assignees: ['bot-a', 'bot-b'] },
  { id: 5, title: 'direct-room', room_id: 'direct:bot-b', updated_at: '2026-06-15T10:00:00Z', assignees: [] },
];
const grouped = groupTasksByWorkDay(tasks, now);
const sorted = sortBotPanelWorkTasks(tasks);
const ownsA = tasks.map(tk => botOwnsTask(tk, 'bot-a'));
const ownsB = tasks.map(tk => botOwnsTask(tk, 'bot-b'));
console.log(JSON.stringify({
  today: grouped.today.map(t => t.id),
  yesterday: grouped.yesterday.map(t => t.id),
  older: grouped.older.map(t => t.id),
  sortedIds: sorted.map(t => t.id),
  ownsA, ownsB,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["today"], [1, 4, 5])
        self.assertEqual(res["yesterday"], [2])
        self.assertEqual(res["older"], [3])
        self.assertEqual(res["sortedIds"][0], 5)
        self.assertEqual(res["ownsA"], [True, True, True, False, False])
        self.assertEqual(res["ownsB"], [False, False, False, False, True])

    def test_build_work_steps_for_task_checklist_and_fallback(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const checklist = buildWorkStepsForTask({ id: 7, title: '릴리스 준비', status: 'in_progress', description: '- [x] 문서 작성\n- [ ] QA 통과\n- [ ] 태그' });
const synthesized = buildWorkStepsForTask({ id: 8, title: '보고서 초안', status: 'review', latest_update: '2단계까지 작성' });
const doneTask = buildWorkStepsForTask({ id: 9, title: '완료됨', status: 'done', latest_update: '배포 완료' });
console.log(JSON.stringify({ checklist, synthesized, doneTask }));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(len(res["checklist"]), 3)
        self.assertEqual(res["checklist"][0]["state"], "done")
        self.assertEqual(res["checklist"][1]["state"], "todo")
        self.assertGreaterEqual(len(res["synthesized"]), 2)
        self.assertTrue(any(s["state"] == "running" or s["state"] == "doing" for s in res["synthesized"]))
        self.assertTrue(all(s["state"] == "done" for s in res["doneTask"]))

    def test_build_kt_trace_summary_bar_dom(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const item = {
  id: 42,
  fromId: 'bot-a',
  fromMe: false,
  raw: { trace: { total_ms: 2500, steps: [
    { kind: 'llm', name: 'plan', dur_ms: 1000 },
    { kind: 'tool', name: 'search', dur_ms: 800 },
    { kind: 'wait', name: 'idle', dur_ms: 700 },
  ] } },
};
const cfg = { id: 'direct:bot-a', name: 'AlphaBot', type: 'direct' };
const wrap = buildKtTraceSummaryBar(item, cfg);
const host = document.getElementById('host');
host.append(wrap);
const toggle = wrap.querySelector('.kt-trace-toggle');
const openBtn = wrap.querySelector('.kt-trace-open-btn');
const stepsEl = wrap.querySelector('.kt-trace-steps');
console.log(JSON.stringify({
  hasWrap: Boolean(wrap),
  toggleAria: toggle.getAttribute('aria-expanded'),
  toggleControls: toggle.getAttribute('aria-controls'),
  toggleText: toggle.textContent,
  openLabel: openBtn.textContent,
  stepsId: stepsEl.id,
  stepsHidden: stepsEl.hidden,
  stepCount: stepsEl.querySelectorAll('.kt-trace-step').length,
  dotKinds: [...stepsEl.querySelectorAll('.kt-trace-dot')].map(d => d.className),
  bubbleOrder: wrap.className,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertTrue(res["hasWrap"])
        self.assertEqual(res["toggleAria"], "false")
        self.assertTrue(res["toggleControls"].startswith("ktTraceSteps"))
        self.assertIn("3단계", res["toggleText"])
        self.assertIn("2.5초", res["toggleText"])
        self.assertEqual(res["openLabel"], "트레이스")
        self.assertEqual(res["stepsId"], res["toggleControls"])
        self.assertTrue(res["stepsHidden"])
        self.assertEqual(res["stepCount"], 3)
        self.assertEqual(res["dotKinds"], ["kt-trace-dot k-llm", "kt-trace-dot k-tool", "kt-trace-dot k-wait"])
        self.assertEqual(res["bubbleOrder"], "kt-trace-wrap")

    def test_side_chat_owning_bot_id(self) -> None:
        script = _build_trace_harness(
            self.html,
            r"""
const mk = (id, members, task) => ({ id, isTaskRoom: true, members, task });
console.log(JSON.stringify({
  singleA: sideChatOwningBotId(mk('task:1', ['bot-a'], { room_id: '' })),
  directRoomB: sideChatOwningBotId(mk('task:2', [], { room_id: 'direct:bot-b' })),
  multi: sideChatOwningBotId(mk('task:3', ['bot-a', 'bot-b'], null)),
  human: sideChatOwningBotId(mk('task:4', ['me'], null)),
  unassigned: sideChatOwningBotId(mk('task:5', [], null)),
  notTask: sideChatOwningBotId({ id: 'grp:1', members: ['bot-a'] }),
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["singleA"], "bot-a")
        self.assertEqual(res["directRoomB"], "bot-b")
        self.assertEqual(res["multi"], "")
        self.assertEqual(res["human"], "")
        self.assertEqual(res["unassigned"], "")
        self.assertEqual(res["notTask"], "")


if __name__ == "__main__":
    unittest.main()
