"""Static and behavior checks for hiding completed task rooms in the web dashboard."""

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
ROOMS_MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
CORE_MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "30-messenger-core.js"
BASE_CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "00-tokens-base.css"

FORBIDDEN_HTML_WRITERS = ("innerHTML", "outerHTML", "insertAdjacentHTML")


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_between(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start) + len(end_marker)
    return text[start:end]


def _extract_top_level_function(text: str, name: str) -> str:
    start = text.index(f"function {name}(")
    try:
        end = text.index("\nfunction ", start + 1)
    except ValueError:
        end = len(text)
    return text[start:end]


def _extract_auto_hide_click_body(rooms_js: str) -> str:
    start_marker = "autoHideBtn.addEventListener('click', () => {"
    end_marker = "\n  });\n  taskSecActs.append(autoHideBtn);"
    start = rooms_js.index(start_marker) + len(start_marker)
    end = rooms_js.index(end_marker, start)
    return rooms_js[start:end]


def _run_bun_json(js_body: str) -> dict:
    bun = shutil.which("bun")
    if bun is None:
        raise unittest.SkipTest("bun is required for hide-completed behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class HideCompletedTaskRoomsWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.rooms_js = ROOMS_MODULE_PATH.read_text(encoding="utf-8")
        cls.core_js = CORE_MODULE_PATH.read_text(encoding="utf-8")
        cls.base_css = BASE_CSS_PATH.read_text(encoding="utf-8")

    def test_zero_forbidden_html_writers(self) -> None:
        for forbidden in FORBIDDEN_HTML_WRITERS:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.html)

    def test_all_script_blocks_pass_node_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for inline script checks")
        scripts = _extract_scripts(self.html)
        self.assertGreaterEqual(len(scripts), 1)
        for idx, script in enumerate(scripts):
            if not script.strip():
                continue
            with self.subTest(script_index=idx):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check: {proc.stderr}")

    def test_storage_key_and_api_contract_present(self) -> None:
        for token in (
            "peers_bridge.hiddenTaskRooms",
            "/api/rooms/hidden",
            "/api/rooms/hide-completed",
            "hidden_room_ids",
            "auto_hide_completed",
            "POST",
            "PUT",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.html)

    def test_fail_open_statuses_for_legacy_hubs(self) -> None:
        for status in ("404", "405", "501"):
            with self.subTest(status=status):
                self.assertIn(status, self.html)
        self.assertIn("isHiddenTaskRoomsApiUnsupported", self.html)

    def test_single_auto_hide_and_individual_controls_present(self) -> None:
        for control_id in (
            "ktmAutoHideCompletedBtn",
            "ktmHideTaskRoomBtn",
        ):
            with self.subTest(control_id=control_id):
                self.assertIn(control_id, self.html)
        for removed_control_id in (
            "ktmBulkHideCompletedBtn",
            "ktmToggleHiddenCompletedBtn",
            "ktmRestoreAllCompletedBtn",
            "ktmHiddenCompletedTaskRooms",
        ):
            with self.subTest(removed_control_id=removed_control_id):
                self.assertNotIn(removed_control_id, self.html)
        self.assertIn("hide-task-room", self.html)
        self.assertIn("restore-task-room", self.html)

    def test_single_toggle_count_label_and_pressed_state_contract(self) -> None:
        rooms_js = self.rooms_js
        self.assertIn(
            "const totalCompletedTaskRooms = visibleCompletedTaskRooms.length + hiddenCompletedTaskRooms.length;",
            rooms_js,
        )
        self.assertIn(
            "totalCompletedTaskRooms > 0 ? t('완료 자동숨김 (' + totalCompletedTaskRooms + ')', 'Auto-hide done (' + totalCompletedTaskRooms + ')') : t('완료 자동숨김', 'Auto-hide done')",
            rooms_js,
        )
        self.assertIn(
            "autoHideBtn.setAttribute('aria-pressed', String(hiddenTaskRoomPrefs.auto_hide_completed));",
            rooms_js,
        )
        controls = _extract_between(
            rooms_js,
            "const taskSecActs = el('div','ktm-task-room-sec-acts');",
            "if (taskSecActs.childNodes.length) taskSec.append(taskSecActs);",
        )
        self.assertEqual(controls.count("taskSecActs.append("), 1)
        self.assertIn("taskSecActs.append(autoHideBtn);", controls)

    def test_pressed_state_css_is_visually_distinct(self) -> None:
        match = re.search(r"\.ktm-task-room-chip\[aria-pressed=\"true\"\][^}]*}", self.base_css)
        self.assertIsNotNone(match)
        rule = match.group(0)
        for declaration in ("border-color", "background", "color"):
            with self.subTest(declaration=declaration):
                self.assertIn(declaration, rule)

    def test_task_section_header_survives_all_hidden(self) -> None:
        self.assertIn("if (taskItems.length || hiddenCompletedTaskRooms.length) {", self.html)
        self.assertIn("const hiddenCompletedTaskRooms = taskItemsAll.filter", self.html)

    def test_sidebar_memo_signature_includes_hidden_state(self) -> None:
        signature = _extract_between(self.html, "const sidebarSig = [", "].join('|');")
        for token in (
            "hiddenTaskRoomPrefs.hidden_room_ids.length",
            "hiddenTaskRoomPrefs.hidden_room_ids.join(',')",
            "hiddenTaskRoomPrefs.auto_hide_completed",
        ):
            with self.subTest(token=token):
                self.assertIn(token, signature)

    def test_individual_restore_keeps_other_completed_rooms_hidden(self) -> None:
        restore = _extract_between(self.html, "function restoreCompletedTaskRoom(roomId) {", "\n}")
        self.assertIn("auto_hide_completed: false", restore)
        self.assertIn("hidden_room_ids", restore)
        self.assertIn("id !== roomId", restore)
        self.assertIn("isCompletedTaskRoom(id)", restore)

    def test_auto_hide_toggle_off_clears_only_completed_room_ids(self) -> None:
        click_body = _extract_auto_hide_click_body(self.rooms_js)
        script = f"""
const t = (ko, en) => ko;
const showToast = () => {{}};
const taskItemsAll = [
  {{ cfg: {{ id: 'task:done-a', task: {{ status: 'done' }} }} }},
  {{ cfg: {{ id: 'task:done-b', task: {{ status: 'completed' }} }} }},
  {{ cfg: {{ id: 'task:active', task: {{ status: 'in_progress' }} }} }},
];
let hiddenTaskRoomPrefs = {{
  auto_hide_completed: true,
  hidden_room_ids: ['task:done-a', 'task:active', 'task:done-b', 'task:manual-other'],
}};
const isTaskRoomHiddenCandidate = (id, task) => Boolean(task && (task.status === 'done' || task.status === 'completed'));
const saved = [];
const saveHiddenTaskRoomPrefs = next => {{
  saved.push(JSON.parse(JSON.stringify(next)));
  hiddenTaskRoomPrefs = {{ ...hiddenTaskRoomPrefs, ...next }};
}};
const renderCalls = [];
const renderMessengerRooms = opts => renderCalls.push(opts || null);
{{
{click_body}
}}
console.log(JSON.stringify({{ saved, hiddenTaskRoomPrefs, renderCalls }}));
"""
        result = _run_bun_json(script)
        self.assertEqual(
            result["saved"],
            [
                {
                    "auto_hide_completed": False,
                    "hidden_room_ids": ["task:active", "task:manual-other"],
                }
            ],
        )
        self.assertEqual(result["hiddenTaskRoomPrefs"]["hidden_room_ids"], ["task:active", "task:manual-other"])
        self.assertFalse(result["hiddenTaskRoomPrefs"]["auto_hide_completed"])
        self.assertEqual(result["renderCalls"], [{"force": True}])

    def test_auto_hide_toggle_on_saves_auto_hide_and_forces_render(self) -> None:
        click_body = _extract_auto_hide_click_body(self.rooms_js)
        script = f"""
const t = (ko, en) => ko;
const showToast = () => {{}};
const taskItemsAll = [
  {{ cfg: {{ id: 'task:done-a', task: {{ status: 'done' }} }} }},
];
let hiddenTaskRoomPrefs = {{ auto_hide_completed: false, hidden_room_ids: [] }};
const isTaskRoomHiddenCandidate = (id, task) => Boolean(task && task.status === 'done');
const saved = [];
const saveHiddenTaskRoomPrefs = next => {{
  saved.push(JSON.parse(JSON.stringify(next)));
  hiddenTaskRoomPrefs = {{ ...hiddenTaskRoomPrefs, ...next }};
}};
const renderCalls = [];
const renderMessengerRooms = opts => renderCalls.push(opts || null);
{{
{click_body}
}}
console.log(JSON.stringify({{ saved, hiddenTaskRoomPrefs, renderCalls }}));
"""
        result = _run_bun_json(script)
        self.assertEqual(result["saved"], [{"auto_hide_completed": True}])
        self.assertNotIn("hidden_room_ids", result["saved"][0])
        self.assertTrue(result["hiddenTaskRoomPrefs"]["auto_hide_completed"])
        self.assertEqual(result["renderCalls"], [{"force": True}])

    def test_save_hidden_prefs_updates_synchronously_and_forces_render(self) -> None:
        save_fn = _extract_top_level_function(self.core_js, "saveHiddenTaskRoomPrefs")
        script = f"""
let hiddenTaskRoomPrefs = {{ hidden_room_ids: ['task:done-a'], auto_hide_completed: true }};
let hiddenTaskRoomPrefsRevision = 0;
const writes = [];
const normalizeHiddenTaskRoomPrefs = raw => ({{
  hidden_room_ids: Array.isArray(raw.hidden_room_ids) ? [...new Set(raw.hidden_room_ids)] : [],
  auto_hide_completed: raw.auto_hide_completed === true,
}});
const saveHiddenTaskRoomPrefsToStorage = () => writes.push(JSON.parse(JSON.stringify(hiddenTaskRoomPrefs)));
const renderCalls = [];
const renderMessengerRooms = opts => renderCalls.push(opts || null);
const syncTaskRoomHideHeaderBtn = () => {{}};
{save_fn}
saveHiddenTaskRoomPrefs(
  {{ auto_hide_completed: false, hidden_room_ids: ['task:active', 'task:manual-other'] }},
  {{ sync: false }},
);
console.log(JSON.stringify({{
  prefs: hiddenTaskRoomPrefs,
  revision: hiddenTaskRoomPrefsRevision,
  writes,
  renderCalls,
}}));
"""
        result = _run_bun_json(script)
        self.assertEqual(
            result["prefs"],
            {"hidden_room_ids": ["task:active", "task:manual-other"], "auto_hide_completed": False},
        )
        self.assertEqual(result["writes"], [result["prefs"]])
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["renderCalls"], [{"force": True}])

    def test_uncompleted_task_rooms_render_directly_without_side_chat_nesting(self) -> None:
        rooms_js = self.rooms_js
        self.assertIn(
            "const sideChatNestedTaskRoomIds = new Set();\n"
            " const sideChatNestedTaskEntries = [];\n"
            " const standaloneTaskItems = taskItems;",
            rooms_js,
        )
        self.assertNotIn("sideChatNestedTaskRoomIds.add(", rooms_js)
        self.assertNotIn("sideChatNestedTaskEntries.push(", rooms_js)
        self.assertIn("for (const e of standaloneTaskItems) renderRoomRow(e);", rooms_js)
        self.assertIn(
            "if (!isMobileViewport() && sideChatNestedTaskEntries.length && e.bot && e.cfg.type === 'direct') {",
            rooms_js,
        )
        self.assertIn("sideChatOwningBotId", rooms_js)

    def test_archive_group_storage_key_and_api_contract_present(self) -> None:
        for token in (
            "peers_bridge.archivedGroupRooms",
            "hidden_group_room_ids",
            "ARCHIVED_GROUP_ROOM_ID_RE",
            "MAX_ARCHIVED_GROUP_ROOM_IDS = 2000",
            "/^grp:[A-Za-z0-9._-]{1,64}$/",
            "normalizeArchivedGroupRoomIds",
            "syncArchivedGroupRoomsFromPayload",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.html)

        save_archive = _extract_between(
            self.html,
            "function saveArchivedGroupRoomPrefs(rawIds, options = {}) {",
            "\n}\nfunction archiveGroupRoom",
        )
        self.assertIn("method: 'PUT'", save_archive)
        self.assertIn(
            "body: JSON.stringify({ hidden_group_room_ids: archivedGroupRoomIdsList() })",
            save_archive,
        )
        self.assertNotIn("hidden_room_ids", save_archive)

    def test_archive_restore_controls_present(self) -> None:
        for control_id in (
            "ktmArchiveGroupRoomBtn",
            "ktmToggleArchivedGroupsBtn",
            "ktmArchivedGroupRooms",
        ):
            with self.subTest(control_id=control_id):
                self.assertIn(control_id, self.html)
        for token in (
            "archiveGroupRoom",
            "restoreArchivedGroupRoom",
            "isGroupRoomArchived",
            "syncGroupRoomArchiveHeaderBtn",
            "restore-group-room",
            "ktm-room-restore-btn",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.html)

        header_button = _extract_between(
            self.html,
            '<button type="button" id="ktmArchiveGroupRoomBtn"',
            "</button>",
        )
        self.assertIn('class="ktm-archive-room-btn"', header_button)
        self.assertIn('aria-pressed="false"', header_button)
        self.assertIn('aria-label="그룹방 보관"', header_button)
        self.assertIn("보관", header_button)

        listener = _extract_between(
            self.html,
            "if ($('ktmArchiveGroupRoomBtn')) {",
            "\n}\nif ($('ktmConfirmTaskDoneBtn'))",
        )
        self.assertIn("isGroupRoomArchived(cfg.id)", listener)
        self.assertIn("restoreArchivedGroupRoom(cfg.id)", listener)
        self.assertIn("archiveGroupRoom(cfg.id)", listener)

    def test_archive_header_button_syncs_only_for_invited_group_rooms(self) -> None:
        sync = _extract_between(
            self.html,
            "function syncGroupRoomArchiveHeaderBtn(cfg) {",
            "\n}\n// --- Task Room Review Controls",
        )
        self.assertIn("roomCfg.type === 'group'", sync)
        self.assertIn("ARCHIVED_GROUP_ROOM_ID_RE.test(roomId)", sync)
        self.assertIn("btn.hidden = !isInvitedGroupRoom", sync)
        self.assertIn("btn.setAttribute('aria-pressed', String(archived))", sync)
        self.assertIn("t('보관 해제', 'Restore')", sync)
        self.assertIn("t('보관', 'Archive')", sync)
        self.assertIn("btn.dataset.roomId = roomId", sync)

        header_actions = _extract_between(
            self.html,
            "function syncMessengerHeaderActions(cfg, directPeer, isHistory, isPeerPair) {",
            "const readHubBotRoom",
        )
        self.assertIn("syncGroupRoomArchiveHeaderBtn(cfg)", header_actions)

    def test_archive_sidebar_partitioning_and_unread_badges(self) -> None:
        signature = _extract_between(self.html, "const sidebarSig = [", "].join('|');")
        for token in (
            "archivedGroupRoomIds.size",
            "archivedGroupRoomIdsList().join(',')",
            "showArchivedGroupRooms",
        ):
            with self.subTest(token=token):
                self.assertIn(token, signature)

        self.assertIn(
            "(!isGroupRoomArchived(e.id) || (e.pendingApprovals || 0) > 0)",
            self.html,
        )
        self.assertIn(
            "const activePinnedRoomIds = pinnedRoomIds.filter(id => !isGroupRoomArchived(id));",
            self.html,
        )
        self.assertIn(
            "if (visibleGroupItems.length || archivedGroupRooms.length) {",
            self.html,
        )
        self.assertIn("archivedGroupUnreadCount", self.html)
        self.assertIn("ktm-archived-unread-badge", self.html)
        self.assertIn("unread-dot", self.html)
        self.assertIn("ev.stopPropagation()", self.html)

    def test_archive_restore_controls_have_korean_and_english_i18n(self) -> None:
        for token in (
            "t('보관 해제', 'Restore')",
            "t('보관', 'Archive')",
            "'보관된 그룹방 ('",
            "'Archived groups ('",
            "t('복원', 'Restore')",
            "t('보관된 그룹방 목록 접기', 'Collapse archived group rooms')",
            "t('보관된 그룹방 목록 펼치기', 'Expand archived group rooms')",
            "t('그룹방을 보관했습니다.', 'Archived the group room.')",
            "t('보관된 그룹방을 복원했습니다.', 'Restored the archived group room.')",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.html)

    def test_snapshot_and_hidden_payloads_sync_archived_group_state(self) -> None:
        self.assertIn(
            "if (Array.isArray(latest.hidden_group_room_ids) || archivedGroupRoomIds.size) syncArchivedGroupRoomsFromPayload(latest);",
            self.html,
        )
        sync_payload = _extract_between(
            self.html,
            "function syncArchivedGroupRoomsFromPayload(payload) {",
            "\n}\nfunction isGroupRoomArchived",
        )
        self.assertIn("payload.hidden_group_room_ids", sync_payload)
        self.assertIn(": []", sync_payload)

    def test_task_room_hidden_payload_does_not_write_group_archive_ids(self) -> None:
        save_hidden = _extract_between(
            self.html,
            "function saveHiddenTaskRoomPrefs(next, options = {}) {",
            "\n}\nfunction hideCompletedTaskRoom",
        )
        self.assertIn("hidden_room_ids: hiddenTaskRoomPrefs.hidden_room_ids", save_hidden)
        self.assertIn("auto_hide_completed: hiddenTaskRoomPrefs.auto_hide_completed", save_hidden)
        self.assertNotIn("hidden_group_room_ids", save_hidden)
        self.assertIn("archivedRevision === archivedGroupRoomPrefsRevision", save_hidden)


if __name__ == "__main__":
    unittest.main()
