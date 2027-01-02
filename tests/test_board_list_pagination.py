"""Task Board List view pagination contract + behavior tests.

Covers:
1. Pure pagination helpers in ``05-pure-helpers-b.js`` (page sizes 20/50/100,
   clamping, empty lists, task deep-link page lookup, compact page numbers).
2. Stateful pagination controller + DOM pager in ``60-ux-r3-r10-a.js``:
   filter changes reset to page 1, page switches stay put, focused pager button
   is restored (with disabled fallback), page-size persistence, bulk-bar header
   checkbox ``checked``/``indeterminate`` sync, and page-scoped select-all.
3. Thin guarded hooks + line cap in ``40-board-routing.js``, markup placement
   outside the horizontally scrolling list container, active-pill WCAG tokens in
   CSS, KO/EN aria-label wiring, and rebuilt ``dashboard.html`` parity.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_saved_views_and_palette import (
    _FAKE_DOM_JS,
    _extract_js_function,
    _run_node_json,
)

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
DASHBOARD_DIR = ROOT / "web" / "dashboard"
PURE_HELPERS_PATH = DASHBOARD_DIR / "js" / "05-pure-helpers-b.js"
ONBOARDING_JS_PATH = DASHBOARD_DIR / "js" / "20-onboarding-guide.js"
BOARD_ROUTING_PATH = DASHBOARD_DIR / "js" / "40-board-routing.js"
UX_R3_R10_A_PATH = DASHBOARD_DIR / "js" / "60-ux-r3-r10-a.js"
MARKUP_PATH = DASHBOARD_DIR / "markup" / "00-shell-board-schedule.html"
CSS_PATH = DASHBOARD_DIR / "styles" / "20-ux-r1-r10.css"

PURE_HELPER_NAMES = (
    "normalizeBoardListPageSize",
    "computeBoardListPageWindow",
    "sliceBoardListPage",
    "resolveBoardListPageForTask",
    "buildBoardListPageNumbers",
)

PAGER_CONTROLLER_NAMES = (
    "readBoardListPageSizePref",
    "persistBoardListPageSizePref",
    "boardListFilterKey",
    "boardListPageSig",
    "setBoardListPage",
    "setBoardListPageSize",
    "paginateBoardList",
    "renderBoardListPager",
)


# Extend the shared fake DOM matcher for bare attribute selectors used by the pager
# (``[data-pager-key="prev"]`` / ``[aria-current="page"]``).
_ATTR_SELECTOR_PATCH = r"""
const __origFakeMatches = FakeElement.prototype.matches;
FakeElement.prototype.matches = function(selector) {
 const sel = String(selector || '').trim();
 const attrSel = /^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/.exec(sel);
 if (attrSel) {
  if (attrSel[2] !== undefined) return this.getAttribute(attrSel[1]) === attrSel[2];
  return this.getAttribute(attrSel[1]) != null;
 }
 return __origFakeMatches.call(this, selector);
};
"""


def _extract_all(path: Path, names: tuple[str, ...]) -> str:
    source = path.read_text(encoding="utf-8")
    return "\n".join(_extract_js_function(source, name) for name in names)


def _run_js(js_body: str) -> dict:
    script = js_body + "\nconsole.log(JSON.stringify(out));\n"
    return _run_node_json(script)


class BoardListPaginationPureHelperTests(unittest.TestCase):
    def test_normalize_window_slice_resolve_and_page_numbers(self) -> None:
        extracted = _extract_all(PURE_HELPERS_PATH, PURE_HELPER_NAMES)
        out = _run_js(
            extracted
            + r"""
const out = {};
out.normalize = [undefined, null, 'abc', 0, -5, 20, '50', 100, 75, NaN, '20']
 .map(v => normalizeBoardListPageSize(v));
out.windows = {
 a: computeBoardListPageWindow(45, 2, 20),
 b: computeBoardListPageWindow(45, 99, 20),
 c: computeBoardListPageWindow(45, undefined, 100),
 d: computeBoardListPageWindow(0, 3, 20),
 e: computeBoardListPageWindow(undefined, undefined, 'bad'),
 f: computeBoardListPageWindow(45, -4, 20),
};
const sorted = Array.from({ length: 45 }, (_, i) => ({ id: i + 1 }));
const s2 = sliceBoardListPage(sorted, 2, 20);
const s3 = sliceBoardListPage(sorted, 3, 20);
const sEmpty = sliceBoardListPage([], 4, 20);
const sUndef = sliceBoardListPage(undefined, undefined, undefined);
out.slices = {
 page2: { len: s2.items.length, first: s2.items[0].id, last: s2.items[s2.items.length - 1].id, meta: s2.meta },
 page3: { len: s3.items.length, first: s3.items[0].id, last: s3.items[s3.items.length - 1].id, meta: s3.meta },
 empty: { len: sEmpty.items.length, meta: sEmpty.meta },
 undef: { len: sUndef.items.length, meta: sUndef.meta },
};
out.resolve = {
 t23: resolveBoardListPageForTask(sorted, 23, 20),
 t41: resolveBoardListPageForTask(sorted, 41, 20),
 t45str: resolveBoardListPageForTask(sorted, '45', 20),
 t99: resolveBoardListPageForTask(sorted, 99, 20),
 missing: resolveBoardListPageForTask(sorted, undefined, 20),
 empty: resolveBoardListPageForTask([], 1, 20),
};
out.pages = {
 one: buildBoardListPageNumbers(1, 1),
 two: buildBoardListPageNumbers(1, 2),
 mid: buildBoardListPageNumbers(5, 12),
 first: buildBoardListPageNumbers(1, 12),
 last: buildBoardListPageNumbers(12, 12),
 nearStart: buildBoardListPageNumbers(2, 12),
 nearStart4: buildBoardListPageNumbers(4, 12),
 small: buildBoardListPageNumbers(1, 3),
 invalid: buildBoardListPageNumbers(0, 0),
 clamped: buildBoardListPageNumbers(0, 5),
};
"""
        )
        self.assertEqual(out["normalize"], [20, 20, 20, 20, 20, 20, 50, 100, 20, 20, 20])
        self.assertEqual(
            out["windows"]["a"],
            {
                "page": 2,
                "pageSize": 20,
                "totalItems": 45,
                "totalPages": 3,
                "startIdx": 20,
                "endIdx": 40,
                "startItem": 21,
                "endItem": 40,
            },
        )
        self.assertEqual(out["windows"]["b"]["page"], 3)
        self.assertEqual(out["windows"]["b"]["startItem"], 41)
        self.assertEqual(out["windows"]["b"]["endItem"], 45)
        self.assertEqual(out["windows"]["c"]["page"], 1)
        self.assertEqual(out["windows"]["c"]["pageSize"], 100)
        self.assertEqual(out["windows"]["c"]["totalPages"], 1)
        self.assertEqual(out["windows"]["c"]["endItem"], 45)
        self.assertEqual(
            out["windows"]["d"],
            {
                "page": 1,
                "pageSize": 20,
                "totalItems": 0,
                "totalPages": 1,
                "startIdx": 0,
                "endIdx": 0,
                "startItem": 0,
                "endItem": 0,
            },
        )
        self.assertEqual(
            out["windows"]["e"],
            {
                "page": 1,
                "pageSize": 20,
                "totalItems": 0,
                "totalPages": 1,
                "startIdx": 0,
                "endIdx": 0,
                "startItem": 0,
                "endItem": 0,
            },
        )
        self.assertEqual(out["windows"]["f"]["page"], 1)
        self.assertEqual(out["slices"]["page2"]["len"], 20)
        self.assertEqual(out["slices"]["page2"]["first"], 21)
        self.assertEqual(out["slices"]["page2"]["last"], 40)
        self.assertEqual(out["slices"]["page3"]["len"], 5)
        self.assertEqual(out["slices"]["page3"]["first"], 41)
        self.assertEqual(out["slices"]["page3"]["last"], 45)
        self.assertEqual(out["slices"]["empty"]["len"], 0)
        self.assertEqual(out["slices"]["empty"]["meta"]["totalItems"], 0)
        self.assertEqual(out["slices"]["undef"]["len"], 0)
        self.assertEqual(out["slices"]["undef"]["meta"]["pageSize"], 20)
        self.assertEqual(out["resolve"], {"t23": 2, "t41": 3, "t45str": 3, "t99": None, "missing": None, "empty": None})
        self.assertEqual(out["pages"]["one"], [1])
        self.assertEqual(out["pages"]["two"], [1, 2])
        self.assertEqual(out["pages"]["mid"], [1, "...", 4, 5, 6, "...", 12])
        self.assertEqual(out["pages"]["first"], [1, 2, "...", 12])
        self.assertEqual(out["pages"]["last"], [1, "...", 11, 12])
        self.assertEqual(out["pages"]["nearStart"], [1, 2, 3, "...", 12])
        self.assertEqual(out["pages"]["nearStart4"], [1, "...", 3, 4, 5, "...", 12])
        self.assertEqual(out["pages"]["small"], [1, 2, 3])
        self.assertEqual(out["pages"]["invalid"], [1])
        self.assertEqual(out["pages"]["clamped"], [1, 2, "...", 5])


class BoardListPagerControllerTests(unittest.TestCase):
    def _run_pager_script(self) -> dict:
        extracted = _extract_all(PURE_HELPERS_PATH, PURE_HELPER_NAMES) + "\n" + _extract_all(UX_R3_R10_A_PATH, PAGER_CONTROLLER_NAMES)
        script = (
            _FAKE_DOM_JS
            + _ATTR_SELECTOR_PATCH
            + "\n"
            + extracted
            + r"""
const document = new FakeDocument();
const storage = makeMemoryStorage();
const localStorage = storage;
document.addElement('boardListPager', 'nav');
const wrap = document.addElement('boardListWrap', 'div');
function $(id) { return document.getElementById(id); }
function t(ko, en) { return String(ko); }
function el(tag, cls, content) {
 const node = document.createElement(tag);
 if (cls) node.className = cls;
 if (content != null) node.textContent = String(content);
 return node;
}
let boardSearchQuery = '';
let boardFilter = '';
let boardAssigneeFilter = '';
let boardStatusFilter = '';
let boardHighOnly = false;
let boardUnassignedOnly = false;
let boardHideDone = false;
const boardMultiFilterCriteria = { status: 'all', priority: 'all', assignee: 'all', age: 'all', hasChecklist: 'all' };
let boardListSort = { key: 'updated', dir: 'desc' };
let boardViewMode = 'list';
var BOARD_LIST_PAGE_SIZE_STORAGE_KEY = 'peers_bridge.boardListPageSize';
var boardListPage = 1;
var boardListPageSize = normalizeBoardListPageSize(readBoardListPageSizePref());
var boardListLastFilterKey = '';
let renderSorted = null;
let renderCalls = 0;
function renderBoard() { renderCalls += 1; if (renderSorted) paginateBoardList(renderSorted); }
const out = {};
const sorted = Array.from({ length: 45 }, (_, i) => ({ id: i + 1 }));
const pager = $('boardListPager');
const currentText = () => { const cur = pager.querySelector('[aria-current="page"]'); return cur ? cur.textContent : null; };
const infoText = () => { const n = pager.querySelector('.board-list-pager-info'); return n ? n.textContent : ''; };
const focusedKey = () => (document.activeElement && document.activeElement.getAttribute ? document.activeElement.getAttribute('data-pager-key') : null);

out.initialSize = boardListPageSize;
boardListPage = 3;
boardListLastFilterKey = boardListFilterKey();
const items3 = paginateBoardList(sorted);
out.page3 = {
 ids: items3.map(x => x.id),
 page: boardListPage,
 hidden: pager.hidden,
 info: infoText(),
 current: currentText(),
 sizeLabels: pager.querySelectorAll('.board-list-pager-size').map(b => b.textContent),
 sizePressed: pager.querySelectorAll('.board-list-pager-size').map(b => b.getAttribute('aria-pressed')),
 pageButtons: pager.querySelectorAll('.board-list-pager-page').map(b => b.getAttribute('data-pager-key')),
 dots: pager.querySelectorAll('.board-list-pager-dots').length,
 prevDisabled: pager.querySelector('[data-pager-key="prev"]').disabled,
 nextDisabled: pager.querySelector('[data-pager-key="next"]').disabled,
 selectCount: pager.querySelectorAll('select').length,
 optionCount: pager.querySelectorAll('option').length,
};

boardSearchQuery = 'alpha';
const sigAfterFilter = boardListPageSig();
const itemsReset = paginateBoardList(sorted);
out.filterReset = {
 sig: sigAfterFilter,
 page: boardListPage,
 count: itemsReset.length,
 firstId: itemsReset[0].id,
 lastId: itemsReset[itemsReset.length - 1].id,
 info: infoText(),
 current: currentText(),
};

boardListPage = 99;
boardListLastFilterKey = boardListFilterKey();
const itemsClamp = paginateBoardList(sorted.slice(0, 25));
out.clamp = {
 page: boardListPage,
 count: itemsClamp.length,
 firstId: itemsClamp[0].id,
 lastId: itemsClamp[itemsClamp.length - 1].id,
 current: currentText(),
};

boardListLastFilterKey = boardListFilterKey();
boardListPage = 1;
paginateBoardList([]);
out.emptyPager = { hidden: pager.hidden, childCount: pager.children.length };

boardViewMode = 'board';
renderBoardListPager({ totalItems: 45, pageSize: 20, page: 1, totalPages: 3, startItem: 1, endItem: 20 });
out.hiddenBoard = { hidden: pager.hidden, childCount: pager.children.length };
boardViewMode = 'list';
renderBoardListPager({ totalItems: 20, pageSize: 20, page: 1, totalPages: 1, startItem: 1, endItem: 20 });
out.hiddenSmall = { hidden: pager.hidden, childCount: pager.children.length };
renderBoardListPager(null);
out.hiddenNull = { hidden: pager.hidden, childCount: pager.children.length };

boardSearchQuery = '';
boardListPage = 1;
boardListPageSize = 20;
boardListLastFilterKey = boardListFilterKey();
renderSorted = sorted;
paginateBoardList(sorted);
wrap.scrollTop = 75;
const size50Btn = pager.querySelector('[data-pager-key="size-50"]');
size50Btn.focus();
size50Btn.click();
out.size50 = {
 size: boardListPageSize,
 page: boardListPage,
 stored: storage.getItem('peers_bridge.boardListPageSize'),
 hidden: pager.hidden,
 pressed: pager.querySelectorAll('.board-list-pager-size').map(b => b.getAttribute('aria-pressed')),
 labels: pager.querySelectorAll('.board-list-pager-size').map(b => b.textContent),
 pageButtonCount: pager.querySelectorAll('.board-list-pager-page').length,
 stepCount: pager.querySelectorAll('.board-list-pager-step').length,
 info: infoText(),
 focused: focusedKey(),
 scrollTop: wrap.scrollTop,
};
const size20Btn = pager.querySelector('[data-pager-key="size-20"]');
size20Btn.focus();
size20Btn.click();
out.size20 = {
 size: boardListPageSize,
 page: boardListPage,
 stored: storage.getItem('peers_bridge.boardListPageSize'),
 pressed: pager.querySelectorAll('.board-list-pager-size').map(b => b.getAttribute('aria-pressed')),
 info: infoText(),
 focused: focusedKey(),
 current: currentText(),
};

const clickKey = key => {
 const btn = pager.querySelector('[data-pager-key="' + key + '"]');
 btn.focus();
 btn.click();
};
wrap.scrollTop = 99;
clickKey('next');
out.nextToPage2 = { page: boardListPage, current: currentText(), focused: focusedKey(), scrollTop: wrap.scrollTop, calls: renderCalls };
clickKey('next');
out.nextToPage3 = {
 page: boardListPage,
 current: currentText(),
 focused: focusedKey(),
 prevDisabled: pager.querySelector('[data-pager-key="prev"]').disabled,
 nextDisabled: pager.querySelector('[data-pager-key="next"]').disabled,
};
clickKey('prev');
out.prevToPage2 = { page: boardListPage, current: currentText(), focused: focusedKey() };
clickKey('prev');
out.prevToPage1 = {
 page: boardListPage,
 current: currentText(),
 focused: focusedKey(),
 prevDisabled: pager.querySelector('[data-pager-key="prev"]').disabled,
};
const page2Btn = pager.querySelector('[data-pager-key="page-2"]');
page2Btn.focus();
page2Btn.click();
out.pageNumberFocus = { page: boardListPage, current: currentText(), focused: focusedKey() };

const page3Btn = pager.querySelector('[data-pager-key="page-3"]');
page3Btn.focus();
page3Btn.click();
out.pageNumberLast = { page: boardListPage, current: currentText(), focused: focusedKey() };
"""
        )
        return _run_js(script)

    def test_pager_pagination_filter_reset_size_persistence_and_focus(self) -> None:
        res = self._run_pager_script()
        self.assertEqual(res["initialSize"], 20)
        self.assertEqual(res["page3"], {
            "ids": list(range(41, 46)),
            "page": 3,
            "hidden": False,
            "info": "총 45건 중 41–45",
            "current": "3",
            "sizeLabels": ["20", "50", "100"],
            "sizePressed": ["true", "false", "false"],
            "pageButtons": ["page-1", "page-2", "page-3"],
            "dots": 0,
            "prevDisabled": False,
            "nextDisabled": True,
            "selectCount": 0,
            "optionCount": 0,
        })
        self.assertEqual(res["filterReset"], {
            "sig": "1:20",
            "page": 1,
            "count": 20,
            "firstId": 1,
            "lastId": 20,
            "info": "총 45건 중 1–20",
            "current": "1",
        })
        self.assertEqual(res["clamp"], {
            "page": 2,
            "count": 5,
            "firstId": 21,
            "lastId": 25,
            "current": "2",
        })
        self.assertEqual(res["emptyPager"], {"hidden": True, "childCount": 0})
        self.assertEqual(res["hiddenBoard"], {"hidden": True, "childCount": 0})
        self.assertEqual(res["hiddenSmall"], {"hidden": True, "childCount": 0})
        self.assertEqual(res["hiddenNull"], {"hidden": True, "childCount": 0})
        self.assertEqual(res["size50"], {
            "size": 50,
            "page": 1,
            "stored": "50",
            "hidden": False,
            "pressed": ["false", "true", "false"],
            "labels": ["20", "50", "100"],
            "pageButtonCount": 0,
            "stepCount": 0,
            "info": "총 45건 중 1–45",
            "focused": "size-50",
            "scrollTop": 0,
        })
        self.assertEqual(res["size20"], {
            "size": 20,
            "page": 1,
            "stored": "20",
            "pressed": ["true", "false", "false"],
            "info": "총 45건 중 1–20",
            "focused": "size-20",
            "current": "1",
        })
        self.assertEqual(res["nextToPage2"]["page"], 2)
        self.assertEqual(res["nextToPage2"]["current"], "2")
        self.assertEqual(res["nextToPage2"]["focused"], "next")
        self.assertEqual(res["nextToPage2"]["scrollTop"], 0)
        self.assertEqual(res["nextToPage3"], {
            "page": 3,
            "current": "3",
            "focused": "prev",
            "prevDisabled": False,
            "nextDisabled": True,
        })
        self.assertEqual(res["prevToPage2"], {"page": 2, "current": "2", "focused": "prev"})
        self.assertEqual(res["prevToPage1"], {
            "page": 1,
            "current": "1",
            "focused": "next",
            "prevDisabled": True,
        })
        self.assertEqual(res["pageNumberFocus"], {"page": 2, "current": "2", "focused": "page-2"})
        self.assertEqual(res["pageNumberLast"], {"page": 3, "current": "3", "focused": "page-3"})

    def test_focus_jump_sync_sets_page_and_filter_key_without_snap_back(self) -> None:
        extracted = _extract_all(PURE_HELPERS_PATH, PURE_HELPER_NAMES) + "\n" + _extract_all(
            UX_R3_R10_A_PATH, ("boardListFilterKey", "boardListPageSig", "syncBoardListPageForTask")
        )
        out = _run_js(
            extracted
            + r"""
var boardListPage = 1;
var boardListPageSize = 20;
var boardListLastFilterKey = '';
let boardViewMode = 'list';
let boardSearchQuery = '';
let boardFilter = '';
let boardAssigneeFilter = '';
let boardStatusFilter = '';
let boardHighOnly = false;
let boardUnassignedOnly = false;
let boardHideDone = false;
const boardMultiFilterCriteria = { status: 'all' };
let boardListSort = { key: 'title', dir: 'asc' };
const tasks = Array.from({ length: 45 }, (_, i) => ({
 id: i + 1,
 title: i >= 20 ? 'keep task ' + (i + 1) : 'other ' + (i + 1),
 status: 'queued',
}));
function boardTasks() { return tasks; }
function filterBoardTasksWithStatus(list, opts) {
 const q = String(opts.query || '').toLowerCase();
 return q ? list.filter(tk => String(tk.title || '').toLowerCase().includes(q)) : list.slice();
}
function applyBoardMultiFilter(list) { return list; }
function sortBoardTasks(list, key, dir) {
 return list.slice().sort((a, b) => (dir === 'desc' ? b.id - a.id : a.id - b.id));
}
function boardLinkedSchedulesByTaskId() { return null; }
function displayName(id) { return String(id); }
const out = {};
syncBoardListPageForTask(23);
out.jump23 = { page: boardListPage, sig: boardListPageSig(), keySynced: boardListLastFilterKey === boardListFilterKey() };
syncBoardListPageForTask(45);
out.jump45 = { page: boardListPage, sig: boardListPageSig() };
syncBoardListPageForTask(1);
out.jump1 = { page: boardListPage, sig: boardListPageSig() };
syncBoardListPageForTask(999);
out.jumpMissing = { page: boardListPage };
boardViewMode = 'board';
syncBoardListPageForTask(23);
out.boardModeNoChange = { page: boardListPage };
boardViewMode = 'list';
boardSearchQuery = 'keep';
syncBoardListPageForTask(42);
out.filteredJump = { page: boardListPage, sig: boardListPageSig() };
boardSearchQuery = 'other';
out.filterChangeReset = { sig: boardListPageSig(), page: boardListPage };
"""
        )
        self.assertEqual(out["jump23"], {"page": 2, "sig": "2:20", "keySynced": True})
        self.assertEqual(out["jump45"], {"page": 3, "sig": "3:20"})
        self.assertEqual(out["jump1"], {"page": 1, "sig": "1:20"})
        self.assertEqual(out["jumpMissing"], {"page": 1})
        self.assertEqual(out["boardModeNoChange"], {"page": 1})
        self.assertEqual(out["filteredJump"], {"page": 2, "sig": "2:20"})
        self.assertEqual(out["filterChangeReset"], {"sig": "1:20", "page": 1})


class BoardListSelectAllPaginationTests(unittest.TestCase):
    def test_page_scoped_select_all_preserves_other_pages_and_syncs_header(self) -> None:
        extracted = (
            _extract_all(PURE_HELPERS_PATH, PURE_HELPER_NAMES)
            + "\n"
            + _extract_js_function(BOARD_ROUTING_PATH.read_text(encoding="utf-8"), "renderBoardListTable")
            + "\n"
            + _extract_all(UX_R3_R10_A_PATH, ("paginateBoardList", "renderBoardListPager", "renderBoardBulkBar"))
        )
        script = (
            _FAKE_DOM_JS
            + _ATTR_SELECTOR_PATCH
            + "\n"
            + extracted
            + r"""
const document = new FakeDocument();
function t(ko, en) { return String(ko); }
function text(v) { return String(v == null ? '' : v); }
function el(tag, cls, content) {
 const node = document.createElement(tag);
 if (cls) node.className = cls;
 if (content != null) node.textContent = text(content);
 return node;
}
function $(id) { return document.getElementById(id); }
let boardListSort = { key: 'updated', dir: 'desc' };
function sortBoardTasks(list) { return Array.isArray(list) ? list.slice() : []; }
function persistBoardListSort() {}
function writeWorkspaceRouteHash() {}
function resetBoardFilters() {}
function peerActivity() { return { state: 'idle' }; }
function colorForEndpoint() { return '#000000'; }
function displayName(id) { return String(id || ''); }
function createKubaiIcon() { return document.createElement('span'); }
function roomConfig(id) { return { id, name: '알파 봇' }; }
const selected = new Set();
const selectedTaskIds = {
 get size() { return selected.size; },
 has(id) { return selected.has(Number(id)); },
 selectAll(ids) { for (const id of ids) selected.add(Number(id)); },
 setSelected(id, v) { if (v) selected.add(Number(id)); else selected.delete(Number(id)); },
 ids() { return [...selected]; },
 clear() { selected.clear(); },
};
const BOARD_STATUSES = [
 { id: 'queued', ko: '대기', en: 'Queued' },
 { id: 'in_progress', ko: '진행 중', en: 'In Progress' },
 { id: 'review', ko: '확인 필요', en: 'Review' },
 { id: 'done', ko: '완료', en: 'Done' },
];
let boardAssigneeFilter = '';
let boardSearchQuery = '';
let boardHighOnly = false;
let boardUnassignedOnly = false;
let boardHideDone = false;
let boardStatusFilter = '';
let boardViewMode = 'list';
let boardOpen = true;
var boardListPage = 1;
var boardListPageSize = 20;
var boardListLastFilterKey = '';
let renderCalls = 0;
function renderBoard() { renderCalls += 1; }
function moveTaskStatus() {}
document.addElement('boardListTable', 'table');
document.addElement('boardBulkBar', 'div');
document.addElement('boardBulkCount', 'span');
const out = {};
const tasks = Array.from({ length: 45 }, (_, i) => ({
 id: i + 1,
 title: '업무 ' + (i + 1),
 status: 'queued',
 priority: 'normal',
 assignees: [],
 room_id: '',
 created_at: '2026-01-01T00:00:00Z',
 updated_at: '2026-01-02T00:00:00Z',
}));
const rows = () => $('boardListTable').querySelectorAll('.board-list-row');
const head = () => $('boardListTable').querySelector('thead').querySelector('.task-select-cb');
const rowChecked = () => rows().filter(r => r.querySelector('.task-select-cb').checked).length;
renderBoardListTable(tasks, new Map(), 45);
renderBoardBulkBar();
out.initial = {
 rowCount: rows().length,
 firstId: rows()[0].dataset.taskId,
 lastId: rows()[rows().length - 1].dataset.taskId,
 headerAria: head().getAttribute('aria-label'),
 headerChecked: head().checked,
 headerIndeterminate: head().indeterminate,
 selectCount: $('boardListTable').querySelectorAll('select').length,
 optionCount: $('boardListTable').querySelectorAll('option').length,
};
const row1Cb = rows()[0].querySelector('.task-select-cb');
row1Cb.checked = true;
row1Cb.dispatchEvent(makeFakeEvent('change', row1Cb));
out.rowSelect = {
 selected: [...selected].sort((a, b) => a - b),
 headerChecked: head().checked,
 headerIndeterminate: head().indeterminate,
 bulkCount: $('boardBulkCount').textContent,
};
const h1 = head();
h1.checked = true;
h1.dispatchEvent(makeFakeEvent('change', h1));
out.page1SelectAll = {
 size: selected.size,
 min: Math.min(...selected),
 max: Math.max(...selected),
 has21: selected.has(21),
};
boardListPage = 2;
renderBoardListTable(tasks, new Map(), 45);
renderBoardBulkBar();
out.page2Initial = {
 rowIds: rows().map(r => Number(r.dataset.taskId)),
 selectedSize: selected.size,
 headerChecked: head().checked,
 headerIndeterminate: head().indeterminate,
};
const h2 = head();
h2.checked = true;
h2.dispatchEvent(makeFakeEvent('change', h2));
out.page2SelectAll = {
 size: selected.size,
 has1: selected.has(1),
 has20: selected.has(20),
 has21: selected.has(21),
 has40: selected.has(40),
 has41: selected.has(41),
};
renderBoardListTable(tasks, new Map(), 45);
renderBoardBulkBar();
out.page2AfterSelectRender = {
 headerChecked: head().checked,
 headerIndeterminate: head().indeterminate,
 rowCheckedCount: rowChecked(),
};
const h2b = head();
h2b.checked = false;
h2b.dispatchEvent(makeFakeEvent('change', h2b));
out.page2Deselect = {
 size: selected.size,
 has1: selected.has(1),
 has20: selected.has(20),
 has21: selected.has(21),
};
renderBoardListTable(tasks, new Map(), 45);
renderBoardBulkBar();
out.page2AfterDeselectRender = {
 headerChecked: head().checked,
 headerIndeterminate: head().indeterminate,
 rowCheckedCount: rowChecked(),
};
boardListPage = 1;
renderBoardListTable(tasks, new Map(), 45);
renderBoardBulkBar();
out.backToPage1 = {
 rowCount: rows().length,
 firstId: rows()[0].dataset.taskId,
 headerChecked: head().checked,
 headerIndeterminate: head().indeterminate,
 rowCheckedCount: rowChecked(),
 selectedSize: selected.size,
};
"""
        )
        res = _run_js(script)
        self.assertEqual(
            res["initial"],
            {
                "rowCount": 20,
                "firstId": "1",
                "lastId": "20",
                "headerAria": "이 페이지의 업무 모두 선택",
                "headerChecked": False,
                "headerIndeterminate": False,
                "selectCount": 0,
                "optionCount": 0,
            },
        )
        self.assertEqual(
            res["rowSelect"],
            {
                "selected": [1],
                "headerChecked": False,
                "headerIndeterminate": True,
                "bulkCount": "1개 선택됨",
            },
        )
        self.assertEqual(res["page1SelectAll"], {"size": 20, "min": 1, "max": 20, "has21": False})
        self.assertEqual(
            res["page2Initial"],
            {
                "rowIds": list(range(21, 41)),
                "selectedSize": 20,
                "headerChecked": False,
                "headerIndeterminate": False,
            },
        )
        self.assertEqual(
            res["page2SelectAll"],
            {"size": 40, "has1": True, "has20": True, "has21": True, "has40": True, "has41": False},
        )
        self.assertEqual(
            res["page2AfterSelectRender"],
            {"headerChecked": True, "headerIndeterminate": False, "rowCheckedCount": 20},
        )
        self.assertEqual(res["page2Deselect"], {"size": 20, "has1": True, "has20": True, "has21": False})
        self.assertEqual(
            res["page2AfterDeselectRender"],
            {"headerChecked": False, "headerIndeterminate": False, "rowCheckedCount": 0},
        )
        self.assertEqual(
            res["backToPage1"],
            {
                "rowCount": 20,
                "firstId": "1",
                "headerChecked": True,
                "headerIndeterminate": False,
                "rowCheckedCount": 20,
                "selectedSize": 20,
            },
        )


class BoardListPaginationStaticContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.board_js = BOARD_ROUTING_PATH.read_text(encoding="utf-8")
        cls.ux_js = UX_R3_R10_A_PATH.read_text(encoding="utf-8")
        cls.pure_js = PURE_HELPERS_PATH.read_text(encoding="utf-8")
        cls.markup = MARKUP_PATH.read_text(encoding="utf-8")
        cls.css = CSS_PATH.read_text(encoding="utf-8")
        cls.onboarding_js = ONBOARDING_JS_PATH.read_text(encoding="utf-8")

    def test_module_counts_line_caps_and_trailing_newlines(self) -> None:
        expected_counts = {"styles": 14, "markup": 3, "js": 54}
        modules: list[Path] = []
        for subdir, expected in expected_counts.items():
            category = sorted(p for p in (DASHBOARD_DIR / subdir).iterdir() if p.is_file())
            self.assertEqual(len(category), expected, f"unexpected {subdir} module count")
            modules.extend(category)
        self.assertEqual(len(modules), 71)
        template_includes = re.findall(
            r"<!-- @include ([^\s]+?) -->",
            (DASHBOARD_DIR / "index.template.html").read_text(encoding="utf-8"),
        )
        self.assertEqual(len(template_includes), 71)
        self.assertEqual(
            sorted(template_includes),
            sorted(m.relative_to(DASHBOARD_DIR).as_posix() for m in modules),
        )
        for module in modules:
            data = module.read_bytes()
            self.assertTrue(data.endswith(b"\n"), f"missing trailing newline: {module}")
            self.assertLess(data.count(b"\n"), 2500, f"module exceeds 2,500-line cap: {module}")
        self.assertLess(len(self.board_js.splitlines()), 2495)
        self.assertIn('id="boardListPager"', self.html)

    def test_thin_guarded_hooks_in_board_routing(self) -> None:
        sig_fn = _extract_js_function(self.board_js, "computeBoardContentSig")
        self.assertIn("typeof boardListPageSig === 'function' ? boardListPageSig() : ''", sig_fn)
        list_fn = _extract_js_function(self.board_js, "renderBoardListTable")
        self.assertIn("const paged = typeof paginateBoardList === 'function' ? paginateBoardList(sorted) : sorted;", list_fn)
        self.assertIn("if (typeof renderBoardListPager === 'function') renderBoardListPager({ totalItems: 0 });", list_fn)
        self.assertIn("if (!paged.length) {", list_fn)
        self.assertIn("allCb.setAttribute('aria-label', t('이 페이지의 업무 모두 선택', 'Select all tasks on this page'));", list_fn)
        self.assertIn("selectedTaskIds.selectAll(paged.map(x => x.id))", list_fn)
        self.assertIn("for (const tk of paged) selectedTaskIds.setSelected(tk.id, false);", list_fn)
        self.assertIn("for (const tk of paged) {", list_fn)
        self.assertIn("tr.classList.add('board-list-row');", list_fn)
        self.assertNotIn("boardActiveControl", list_fn)
        self.assertNotIn("computeBoardContentSig", list_fn)
        for forbidden in ("createElement('select')", 'createElement("select")', "el('select'", "createElement('option')", "el('option'", "<select", "<option"):
            self.assertNotIn(forbidden, list_fn)
        focus_fn = _extract_js_function(self.board_js, "focusBoardTask")
        reset_pos = focus_fn.index("if (typeof resetBoardFiltersForRoute === 'function') resetBoardFiltersForRoute();")
        sync_pos = focus_fn.index("if (typeof syncBoardListPageForTask === 'function') syncBoardListPageForTask(tid);")
        mode_pos = focus_fn.index("setBoardMode(true, pushUrl);")
        self.assertLess(reset_pos, sync_pos)
        self.assertLess(sync_pos, mode_pos)
        render_fn = _extract_js_function(self.board_js, "renderBoard")
        self.assertIn("if (typeof renderBoardListPager === 'function' && !isListMode) renderBoardListPager(null);", render_fn)
        # Every reference to the new pagination helpers in 40 must be typeof-guarded.
        for name in ("boardListPageSig", "paginateBoardList", "renderBoardListPager", "syncBoardListPageForTask"):
            for line in self.board_js.splitlines():
                if name in line and f"function {name}" not in line:
                    self.assertIn(f"typeof {name} === 'function'", line, line)

    def test_stateful_controller_uses_var_and_no_dom_sinks(self) -> None:
        for decl in (
            "var boardListPage = 1;",
            "var boardListPageSize = normalizeBoardListPageSize(readBoardListPageSizePref());",
            "var boardListLastFilterKey = '';",
        ):
            self.assertIn(decl, self.ux_js)
        for bad in ("let boardListPage =", "const boardListPage =", "let boardListPageSize =", "let boardListLastFilterKey ="):
            self.assertNotIn(bad, self.ux_js)
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "state.peers"):
            self.assertNotIn(forbidden, self.ux_js)
            self.assertNotIn(forbidden, self.pure_js)
            self.assertNotIn(forbidden, self.html)
        pager_fn = _extract_js_function(self.ux_js, "renderBoardListPager")
        self.assertIn("pager.hidden = true;", pager_fn)
        self.assertIn("pager.replaceChildren();", pager_fn)
        self.assertIn("meta.totalItems > 20", pager_fn)
        self.assertIn("if (!listMode || !meta || !(meta.totalItems > 20))", pager_fn)
        self.assertIn("data-pager-key", pager_fn)
        self.assertIn("aria-current", pager_fn)
        self.assertIn("aria-pressed", pager_fn)
        self.assertIn("focusedKey", pager_fn)
        self.assertIn("target.disabled", pager_fn)
        self.assertNotIn("createElement('select')", pager_fn)
        self.assertNotIn("el('select'", pager_fn)
        self.assertNotIn("<select", pager_fn)
        self.assertNotIn("<option", pager_fn)
        bulk_fn = _extract_js_function(self.ux_js, "renderBoardBulkBar")
        self.assertIn("headCb.checked = rowCbs.length > 0 && checkedCount === rowCbs.length;", bulk_fn)
        self.assertIn("headCb.indeterminate = checkedCount > 0 && checkedCount < rowCbs.length;", bulk_fn)
        self.assertIn(".board-list-row", bulk_fn)
        self.assertIn("peers_bridge.boardListPageSize", self.ux_js)

    def test_markup_css_i18n_and_rebuilt_dashboard(self) -> None:
        wrap_start = self.markup.index('<div id="boardListWrap"')
        wrap_end = self.markup.index('</div>', wrap_start)
        after_wrap = self.markup[wrap_end + len('</div>') :]
        nav = '<nav id="boardListPager" class="board-list-pager" aria-label="업무 목록 페이지" hidden></nav>'
        self.assertTrue(after_wrap.lstrip().startswith(nav), "pager must be a sibling immediately after #boardListWrap")
        timeline_pos = self.markup.index('<div id="boardTimelineWrap"')
        pager_pos = self.markup.index('id="boardListPager"')
        self.assertLess(self.markup.index('id="boardListWrap"'), pager_pos)
        self.assertLess(pager_pos, timeline_pos)
        self.assertIn(nav, self.html)
        onboarding_token = "setAria('boardListPager', '업무 목록 페이지', 'Task list pagination');"
        self.assertIn(onboarding_token, self.onboarding_js)
        self.assertIn(onboarding_token, self.html)
        for token in (
            ".board-list-pager{",
            "width:100%",
            "max-width:100%",
            "box-sizing:border-box",
            "font-variant-numeric:tabular-nums",
            "background:var(--btn-active-bg)",
            "border-color:var(--btn-active-border)",
            "color:var(--btn-active-text)",
            "prefers-reduced-motion: reduce",
            ".board-list-pager [hidden]",
        ):
            with self.subTest(css_token=token):
                if token == ".board-list-pager [hidden]":
                    self.assertIn(".board-list-pager[hidden]{display:none!important}", self.css)
                else:
                    self.assertIn(token, self.css)
        pager_start = self.css.index(".board-list-pager{")
        pager_css = self.css[pager_start : self.css.index(".board-prio-pill{", pager_start)]
        durations = [float(ms) for ms in re.findall(r"transition[^;}]*?(\d+(?:\.\d+)?)ms", pager_css)]
        self.assertTrue(durations)
        self.assertTrue(all(d <= 150 for d in durations), durations)
        self.assertNotIn("transition:all", pager_css.replace(" ", ""))
        self.assertNotIn("\u2014", self.markup[self.markup.index('id="boardListPager"') - 10 : self.markup.index('id="boardListPager"') + 120])
        self.assertNotIn("boardListPager", _extract_js_function(self.board_js, "renderBoardListTable"))
        # Rebuilt dashboard parity under both runtimes.
        for runtime_name in ("bun", "node"):
            runtime = shutil.which(runtime_name)
            if runtime is None:
                continue
            proc = subprocess.run(
                [runtime, str(ROOT / "scripts" / "build_dashboard.mjs"), "--check"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"{runtime_name}: {proc.stderr}{proc.stdout}")


if __name__ == "__main__":
    unittest.main()
