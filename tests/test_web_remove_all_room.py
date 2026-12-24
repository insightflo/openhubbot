"""Web dashboard removal of the built-in 'all' (전체 대화방) broadcast room.

CEO decision: the built-in broadcast room entry is removed from the Web
Dashboard UI so the room list, mobile drawer fallback list, empty-state CTA,
and command palette all default cleanly to the HubBot direct chat
(``direct:hubbot``) instead.  The read-only history room (``전체 대화기록``)
and the HubBot room must remain fully intact, and the broker backend keeps
the ``'all'`` room functional (existing messages are never deleted).

These tests pin the contract:

1. ``32-messenger-room-controls.js`` no longer pushes a pinned ``'all'``
   room-list entry and never opens/selects ``'all'``; the HubBot and history
   entries stay.
2. ``60-ux-r3-r10-a.js`` no longer pushes ``'all'`` into searchable rooms and
   its split-room fallback list is ``[{id:'direct:hubbot'}]``.
3. ``25-command-palette-shortcuts.js`` has no ``'all'`` broadcast shortcut.
4. The static messenger markup defaults to 허브봇 and the history footer CTA
   opens the HubBot room.
5. The built ``dashboard.html`` stays in sync with the modular sources.
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
ROOM_CONTROLS_PATH = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
ROOM_MAIN_PATH = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-main.js"
UX_A_PATH = ROOT / "web" / "dashboard" / "js" / "60-ux-r3-r10-a.js"
PALETTE_PATH = ROOT / "web" / "dashboard" / "js" / "25-command-palette-shortcuts.js"
I18N_PATH = ROOT / "web" / "dashboard" / "js" / "00-i18n-pure-helpers-a.js"
MARKUP_PATH = ROOT / "web" / "dashboard" / "markup" / "20-dialogs-chat-drawers.html"
HUBBOT_DRAWER_PATH = ROOT / "web" / "dashboard" / "js" / "70-hubbot-drawer.js"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class RoomListAllRoomRemovedTest(unittest.TestCase):
    """1) The pinned 'all' broadcast entry is gone from the room list."""

    def setUp(self) -> None:
        self.src = _read(ROOM_CONTROLS_PATH) + _read(ROOM_MAIN_PATH)

    def test_no_pinned_all_room_entry(self) -> None:
        self.assertNotIn("id: allCfg.id", self.src)
        self.assertNotIn("avKind: 'all-av'", self.src)
        self.assertNotIn("전체 봇 동시 지시", self.src)
        self.assertNotIn("hasDraft: draftStore.has('all')", self.src)

    def test_hubbot_room_entry_stays(self) -> None:
        self.assertIn("id: HUBBOT_ROOM_ID, section: 'hub'", self.src)
        self.assertIn("cfg: {id:HUBBOT_ROOM_ID,type:'direct',name:hbSidebar.display_name,members:['hubbot'],sendTargets:['hubbot']}", self.src)

    def test_history_room_entry_stays(self) -> None:
        self.assertIn("const histCfg = roomConfig('history')", self.src)
        self.assertIn("id: histCfg.id, section: 'pinned'", self.src)
        self.assertIn("avKind: 'hist-av'", self.src)

    def test_never_opens_or_selects_all_room(self) -> None:
        self.assertNotIn("openMessengerRoom('all')", self.src)
        self.assertNotIn("selectMessengerRoom('all')", self.src)

    def test_empty_state_cta_opens_hubbot(self) -> None:
        self.assertNotIn("📢 전체 대화방 열기", self.src)
        self.assertIn("t('🤖 허브봇 대화 열기', '🤖 Open HubBot Chat')", self.src)
        self.assertIn("selectMessengerRoom(HUBBOT_ROOM_ID)", self.src)

    def test_default_room_selection_falls_back_to_hubbot(self) -> None:
        self.assertIn("openMessengerRoom(preferredRoom && preferredRoom !== 'all' ? preferredRoom : HUBBOT_ROOM_ID)", self.src)
        self.assertIn("if (isHuman(peer)) openMessengerRoom(HUBBOT_ROOM_ID);", self.src)
        self.assertIn("$('ktmGoAll').addEventListener('click',() => selectMessengerRoom(HUBBOT_ROOM_ID));", self.src)


class SearchRoomsAllRoomRemovedTest(unittest.TestCase):
    """2) Global-search / split-room surfaces no longer include 'all'."""

    def setUp(self) -> None:
        self.src = _read(UX_A_PATH)

    def test_no_push_room_all(self) -> None:
        self.assertNotIn("pushRoom('all'", self.src)
        self.assertNotIn("전체 봇 브로드캐스트 대화방", self.src)

    def test_history_cache_loop_skips_all(self) -> None:
        self.assertIn("if (rid && rid !== 'history' && rid !== 'all') pushRoom(rid, null);", self.src)

    def test_split_room_fallback_is_hubbot(self) -> None:
        self.assertNotIn("[{ id: 'all', name: t('전체 대화방', 'All Room') }]", self.src)
        self.assertIn("[{ id: 'direct:hubbot', name: t('허브봇', 'HubBot') }]", self.src)

    def test_never_opens_all_room(self) -> None:
        self.assertNotIn("openMessengerRoom('all')", self.src)
        self.assertNotIn("activeRoomId = 'all'", self.src)


class CommandPaletteAllRoomRemovedTest(unittest.TestCase):
    """3) The command palette has no 'all' broadcast shortcut."""

    def setUp(self) -> None:
        self.src = _read(PALETTE_PATH)

    def test_no_all_room_palette_entry(self) -> None:
        self.assertNotIn("id: 'room:all'", self.src)
        self.assertNotIn("openMessengerRoom('all')", self.src)
        self.assertNotIn("전체 대화방", self.src)

    def test_room_and_bot_entries_stay(self) -> None:
        self.assertIn("id: 'room:' + grp.id", self.src)
        self.assertIn("id: 'room:' + rid", self.src)


class MessengerMarkupDefaultsTest(unittest.TestCase):
    """4) Static markup defaults to 허브봇 and the footer CTA targets HubBot."""

    def setUp(self) -> None:
        self.markup = _read(MARKUP_PATH)
        self.i18n = _read(I18N_PATH)
        self.hubbot_drawer = _read(HUBBOT_DRAWER_PATH)

    def test_static_room_title_is_hubbot(self) -> None:
        self.assertIn('<h3 id="ktmRoomTitle" class="ktm-head-title">허브봇</h3>', self.markup)
        self.assertNotIn(">전체 대화방</h3>", self.markup)

    def test_history_footer_cta_opens_hubbot(self) -> None:
        self.assertIn('data-i18n="chat.history.open_hubbot"', self.markup)
        self.assertNotIn('data-i18n="chat.history.open_all_room"', self.markup)

    def test_i18n_history_keys_keep_hubbot_copy(self) -> None:
        self.assertIn("'chat.history.open_hubbot':", self.i18n)
        self.assertIn("'허브봇 대화 열기'", self.i18n)
        self.assertIn("'chat.history.footer':", self.i18n)
        self.assertNotIn("'chat.history.open_all_room':", self.i18n)
        self.assertNotIn("전체 대화방으로", self.i18n)

    def test_hubbot_room_id_contract_stays(self) -> None:
        self.assertIn("const HUBBOT_ROOM_ID = 'direct:hubbot';", self.hubbot_drawer)


class BuiltDashboardSyncTest(unittest.TestCase):
    """5) The built dashboard.html reflects the modular sources."""

    def setUp(self) -> None:
        self.html = _read(DASHBOARD_PATH)

    def test_removed_markers_absent_from_build(self) -> None:
        for marker in (
            "id: 'room:all'",
            "pushRoom('all'",
            "id: allCfg.id",
            "avKind: 'all-av'",
            "📢 전체 대화방 열기",
            "전체 봇 동시 지시",
            "chat.history.open_all_room",
        ):
            self.assertNotIn(marker, self.html, f"removed marker still built: {marker}")

    def test_kept_markers_present_in_build(self) -> None:
        for marker in (
            "const HUBBOT_ROOM_ID = 'direct:hubbot';",
            "id: HUBBOT_ROOM_ID, section: 'hub'",
            "id: histCfg.id, section: 'pinned'",
            "t('🤖 허브봇 대화 열기', '🤖 Open HubBot Chat')",
            "data-i18n=\"chat.history.open_hubbot\"",
            "<h3 id=\"ktmRoomTitle\" class=\"ktm-head-title\">허브봇</h3>",
        ):
            self.assertIn(marker, self.html, f"kept marker missing from build: {marker}")


if __name__ == "__main__":
    unittest.main()
