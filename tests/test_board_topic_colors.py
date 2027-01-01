"""Per-topic color coding across Board, List, Schedule + broker persistence.

Locks in:
- the curated 10-color allowlist and non-colliding server auto-assignment
  (`grp:*` rooms, goal parent rooms, active non-default schedule themes; never
  individual `task:N` leaf rooms, least-used fallback beyond 10 open topics),
- `PATCH /api/rooms/:id` color-only patches preserving `updated_at` and
  rejecting unknown palette ids with HTTP 400,
- `PATCH /api/topic-colors` persistence round-trip in `hub_settings`,
- client `normalize()` color preservation and the canonical task/schedule topic
  resolvers (priority order + cycle safety),
- real headless Chrome screenshots across Board (dark/light), List, Schedule,
  and the quick swatch popover saved under `/tmp/topic-colors-qa/`.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-board-topic-colors-token"
PALETTE = ["emerald", "sky", "violet", "amber", "rose", "teal", "indigo", "orange", "cyan", "pink"]
QA_DIR = Path("/tmp/topic-colors-qa")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _broker_env(
    port: int,
    db_path: Path,
    token: str = TOKEN,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "CLAUDE_PEERS_PORT": str(port),
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_DB": str(db_path),
            "CLAUDE_PEERS_HUB_TOKEN": token,
            "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
            "HUBBOT_ROUTINE_INTERVAL_MS": "0",
            "PEERS_SCHEDULE_WAKEUP_INTERVAL_MS": "0",
        }
    )
    for key in (
        "HUBBOT_PROVIDER",
        "HUBBOT_AUTH_TYPE",
        "HUBBOT_MODEL",
        "HUBBOT_BASE_URL",
        "HUBBOT_API_KEY",
        "HUBBOT_RUNTIME",
    ):
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return env


class _BrokerMixin:
    base: str
    db_path: Path
    token: str = TOKEN

    def _wait_health(self, proc: subprocess.Popen, timeout: float = 12.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"broker exited early with code {proc.returncode}")
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Broker failed to start in time")

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        headers = {"Authorization": f"Bearer {self.token}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw.strip() else {})
        except urllib.error.HTTPError as err:
            try:
                raw = err.read().decode("utf-8", errors="replace")
            finally:
                err.close()
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw}
            return err.code, parsed

    def _sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def _sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def _create_bot(self, alias: str = "TopicBot") -> str:
        status, payload = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": "bot", "summary": f"{alias} topic test bot"},
        )
        if status != 201:
            raise AssertionError(f"create bot failed: {status} {payload}")
        bot_id = str(payload["id"])
        self._sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (bot_id,))
        return bot_id

    def _create_room(self, room_id: str, name: str, members: list[str]) -> dict:
        status, payload = self._req("POST", "/api/rooms", {"id": room_id, "name": name, "members": members})
        if status != 201:
            raise AssertionError(f"create room failed: {status} {payload}")
        return payload


class BoardTopicColorServerTests(_BrokerMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=_broker_env(self.port, self.db_path),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._wait_health(self.proc)

    def tearDown(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.tmp.cleanup()

    def test_auto_assignment_grp_theme_not_leaf_and_color_key(self) -> None:
        bot = self._create_bot()
        first = self._create_room("grp:one", "One", [bot])
        second = self._create_room("grp:two", "Two", [bot])
        self.assertIn(first.get("color"), PALETTE)
        self.assertIn(second.get("color"), PALETTE)
        self.assertNotEqual(first["color"], second["color"])
        self.assertEqual(first["color"], "emerald")
        self.assertEqual(second["color"], "sky")

        scheduled_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        status, created_task = self._req(
            "POST",
            "/api/tasks",
            {
                "title": "Themed task",
                "assignees": [bot],
                "scheduled_at": scheduled_at,
                "theme": "테마A",
                "duration_min": 30,
            },
        )
        self.assertEqual(status, 201, created_task)
        status, _ = self._req(
            "POST",
            "/api/tasks",
            {
                "title": "Default themed task",
                "assignees": [bot],
                "scheduled_at": scheduled_at,
                "theme": "업무",
                "duration_min": 30,
            },
        )
        self.assertEqual(status, 201)

        status, snap = self._req("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        topic_colors = snap.get("topic_colors")
        self.assertIsInstance(topic_colors, dict)
        theme_a = topic_colors.get("theme:테마A")
        self.assertIn(theme_a, PALETTE)
        self.assertNotIn(theme_a, {first["color"], second["color"]})
        self.assertNotIn("theme:업무", topic_colors)
        # Snapshot rooms carry the allowlisted color (including nulls).
        room_by_id = {room["id"]: room for room in snap.get("rooms", [])}
        self.assertEqual(room_by_id["grp:one"].get("color"), "emerald")
        self.assertEqual(room_by_id["grp:two"].get("color"), "sky")

        # Legacy uncolored grp room backfills via ensureTopicColors; task:N stays uncolored.
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self._sqlite_exec(
            "INSERT INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at, created_by, auto_created, status, color) "
            "VALUES (?, ?, ?, 0, 0, ?, ?, 'dashboard', 0, 'active', NULL)",
            ("grp:legacy", "Legacy", json.dumps([bot]), now, now),
        )
        self._sqlite_exec(
            "INSERT INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at, created_by, auto_created, status, color) "
            "VALUES (?, ?, ?, 0, 0, ?, ?, 'dashboard', 0, 'active', NULL)",
            ("task:999", "Leaf 999", json.dumps([bot]), now, now),
        )
        status, snap2 = self._req("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        legacy_color = self._sqlite_all("SELECT color FROM chat_rooms WHERE id = 'grp:legacy'")[0][0]
        leaf_color = self._sqlite_all("SELECT color FROM chat_rooms WHERE id = 'task:999'")[0][0]
        self.assertIn(legacy_color, PALETTE)
        self.assertIsNone(leaf_color)
        used_before = {first["color"], second["color"], theme_a}
        self.assertNotIn(legacy_color, used_before)

        # Task leaf topic room API returns the color key (null, never auto-colored).
        leaf_task_id = int(created_task["task"]["id"])
        status, task_room = self._req("POST", f"/api/tasks/{leaf_task_id}/room")
        self.assertEqual(status, 200, task_room)
        self.assertIn("color", task_room["room"])
        self.assertIsNone(task_room["room"]["color"])

        status, listed = self._req("POST", "/list-rooms", {})
        self.assertEqual(status, 200)
        for room in listed["rooms"]:
            self.assertIn("color", room)

    def test_auto_assignment_least_used_beyond_ten_open_topics(self) -> None:
        bot = self._create_bot()
        colors = []
        for index in range(11):
            room = self._create_room(f"grp:topic-{index}", f"Topic {index}", [bot])
            colors.append(room.get("color"))
        self.assertTrue(all(color in PALETTE for color in colors), colors)
        self.assertEqual(len(set(colors[:10])), 10, colors)
        self.assertEqual(colors[11 - 1], "emerald", "11th topic should reuse the least-used (count 1) palette slot")
        self.assertEqual(colors.count("emerald"), 2)

    def test_patch_room_color_only_preserves_updated_at_and_rejects_invalid(self) -> None:
        bot = self._create_bot()
        room = self._create_room("grp:one", "One", [bot])
        original_updated = room["updated_at"]
        self.assertEqual(room["color"], "emerald")
        time.sleep(0.05)

        status, patched = self._req("PATCH", "/api/rooms/grp:one", {"color": "violet"})
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["color"], "violet")
        self.assertEqual(patched["updated_at"], original_updated, "color-only patch must not bump updated_at")

        status, auto = self._req("PATCH", "/api/rooms/grp:one", {"color": "auto"})
        self.assertEqual(status, 200, auto)
        self.assertIn(auto["color"], PALETTE)
        self.assertNotEqual(auto["color"], "violet")
        self.assertEqual(auto["updated_at"], original_updated)

        status, bad = self._req("PATCH", "/api/rooms/grp:one", {"color": "neon"})
        self.assertEqual(status, 400, bad)

        # A content edit still bumps updated_at.
        status, renamed = self._req("PATCH", "/api/rooms/grp:one", {"name": "Renamed", "color": "amber"})
        self.assertEqual(status, 200, renamed)
        self.assertEqual(renamed["color"], "amber")
        self.assertNotEqual(renamed["updated_at"], original_updated)
        self.assertIn("color", renamed)
        self.assertIsNotNone(renamed["updated_at"])

    def test_topic_colors_patch_roundtrip_and_validation(self) -> None:
        bot = self._create_bot()
        scheduled_at = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
        status, created = self._req(
            "POST",
            "/api/tasks",
            {"title": "Theme B task", "assignees": [bot], "scheduled_at": scheduled_at, "theme": "테마B"},
        )
        self.assertEqual(status, 201, created)
        key = "theme:테마B"
        status, snap = self._req("GET", "/api/snapshot")
        self.assertIn(snap["topic_colors"].get(key), PALETTE)
        self.assertNotEqual(snap["topic_colors"].get(key), None)

        status, patched = self._req("PATCH", "/api/topic-colors", {"key": key, "color": "rose"})
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched.get("color"), "rose")
        self.assertEqual(patched.get("topic_colors", {}).get(key), "rose")
        status, snap = self._req("GET", "/api/snapshot")
        self.assertEqual(snap["topic_colors"].get(key), "rose")

        status, bad = self._req("PATCH", "/api/topic-colors", {"key": key, "color": "magenta"})
        self.assertEqual(status, 400, bad)
        status, bad_key = self._req("PATCH", "/api/topic-colors", {"key": "grp:one", "color": "rose"})
        self.assertEqual(status, 400, bad_key)

        status, auto = self._req("PATCH", "/api/topic-colors", {"key": key, "color": "auto"})
        self.assertEqual(status, 200, auto)
        self.assertIn(auto.get("color"), PALETTE)
        self.assertNotEqual(auto.get("color"), "rose", "auto should pick a non-colliding color")
        status, snap = self._req("GET", "/api/snapshot")
        self.assertEqual(snap["topic_colors"].get(key), auto["color"])


_CLIENT_CHECK_JS = r"""
const fs = require('fs');
const vm = require('vm');
const helpers = fs.readFileSync(process.argv[2], 'utf8');
const ten = fs.readFileSync(process.argv[3], 'utf8');
const tenLines = ten.split('\n');
const start = tenLines.findIndex(line => line.startsWith('function normalize('));
if (start < 0) throw new Error('normalize() not found');
let end = start;
while (end < tenLines.length && tenLines[end] !== '}') end += 1;
const normalizeSrc = tenLines.slice(start, end + 1).join('\n');
const ctx = vm.createContext({ text: v => (v === null || v === undefined ? '' : String(v)).trim() });
vm.runInContext(helpers + '\n' + normalizeSrc + '\nthis.__api = { TOPIC_COLOR_PALETTE, normalizeTopicColorId, resolveTaskTopicIdentity, resolveScheduleTopicIdentity, normalize };', ctx);
const api = ctx.__api;
if (api.TOPIC_COLOR_PALETTE.length !== 10) throw new Error('palette length');
const results = {};
const ctxData = {
  tasks: [
    { id: 1, title: 'parent goal', parent_room_id: 'grp:goal', room_id: 'grp:other' },
    { id: 2, title: 'child of goal', parent_room_id: 'grp:goal', room_id: null },
    { id: 3, title: 'chain mid', parent_room_id: 'task:4' },
    { id: 4, title: 'chain top', parent_room_id: 'task:5' },
    { id: 5, title: 'chain goal', parent_room_id: 'grp:goal' },
    { id: 6, title: 'cycle a', parent_room_id: 'task:7', room_id: null },
    { id: 7, title: 'cycle b', parent_room_id: 'task:6', room_id: null },
    { id: 8, title: 'cycle with fallback', parent_room_id: 'task:9', room_id: 'grp:other' },
    { id: 9, title: 'cycle fallback peer', parent_room_id: 'task:8', room_id: null },
    { id: 10, title: 'linked schedule theme', room_id: null },
    { id: 11, title: 'default schedule theme', room_id: null },
    { id: 12, title: 'room id task ref', room_id: 'task:2' },
    { id: 13, title: 'self colored', room_id: null },
    { id: 14, title: 'self uncolored', room_id: null },
  ],
  rooms: [
    { id: 'grp:goal', name: 'Goal', color: 'violet' },
    { id: 'grp:other', name: 'Other', color: 'sky' },
    { id: 'task:13', name: '#13', color: 'amber' },
    { id: 'task:14', name: '#14', color: null },
  ],
  schedules: [
    { id: 1, task_id: 10, theme: 'T1' },
    { id: 2, task_id: 11, theme: '업무' },
    { id: 3, task_id: 11, theme: '' },
    { id: 4, task_id: 1, theme: 'T2', room_id: 'grp:other' },
  ],
  topicColors: { 'theme:T1': 'rose', 'theme:T2': 'teal', 'theme:T3': 'pink' },
};
const byId = Object.fromEntries(ctxData.tasks.map(t => [t.id, t]));
results.parentPriority = api.resolveTaskTopicIdentity(byId[1], ctxData);
results.parentChain = api.resolveTaskTopicIdentity(byId[3], ctxData);
results.grpHigher = api.resolveTaskTopicIdentity(byId[2], ctxData);
results.cycleNull = api.resolveTaskTopicIdentity(byId[6], ctxData);
results.cycleFallback = api.resolveTaskTopicIdentity(byId[8], ctxData);
results.linkedTheme = api.resolveTaskTopicIdentity(byId[10], ctxData);
results.defaultThemeNotIdentity = api.resolveTaskTopicIdentity(byId[11], ctxData);
results.taskRoomRef = api.resolveTaskTopicIdentity(byId[12], ctxData);
results.selfColored = api.resolveTaskTopicIdentity(byId[13], ctxData);
results.selfUncolored = api.resolveTaskTopicIdentity(byId[14], ctxData);
results.schedTaskFirst = api.resolveScheduleTopicIdentity(ctxData.schedules[3], ctxData);
results.schedRoom = api.resolveScheduleTopicIdentity({ id: 9, room_id: 'grp:other', theme: 'T3' }, ctxData);
results.schedTheme = api.resolveScheduleTopicIdentity({ id: 10, room_id: null, theme: 'T3' }, ctxData);
results.schedDefaultTheme = api.resolveScheduleTopicIdentity({ id: 11, theme: '업무' }, ctxData);
const norm = api.normalize({
  peers: [{ id: 'p1' }],
  rooms: [
    { id: 'grp:a', name: 'A', members: ['p1'], bot_relay: true, color: 'rose' },
    { id: 'grp:b', name: 'B', members: ['p1'], color: 'not-a-color' },
  ],
  topic_colors: { 'theme:T1': 'rose', 'theme:Bad': 'bogus' },
});
results.normalizedRooms = norm.rooms;
results.normalizedTopicColors = norm.topic_colors;
console.log(JSON.stringify(results));
"""


class BoardTopicColorClientTests(unittest.TestCase):
    def test_client_normalize_and_topic_resolvers(self) -> None:
        node = shutil.which("node")
        if not node:
            raise unittest.SkipTest("node is required for client resolver tests")
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "check_topic_colors.js"
            script.write_text(_CLIENT_CHECK_JS, encoding="utf-8")
            proc = subprocess.run(
                [node, str(script), str(REPO_ROOT / "web/dashboard/js/05-pure-helpers-b.js"), str(REPO_ROOT / "web/dashboard/js/10-topology-canvas-a.js")],
                capture_output=True,
                text=True,
                timeout=30,
            )
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        r = json.loads(proc.stdout)

        # 1. parent_room_id beats room_id, linked schedule theme, and self color.
        self.assertEqual(r["parentPriority"], {"key": "room:grp:goal", "label": "Goal", "color": "violet", "roomId": "grp:goal", "themeKey": None})
        # parent chain task:M -> task:M -> grp resolves with cycle guard.
        self.assertEqual(r["parentChain"]["roomId"], "grp:goal")
        self.assertEqual(r["parentChain"]["color"], "violet")
        # 2. grp room_id when no parent.
        self.assertEqual(r["grpHigher"]["key"], "room:grp:goal")
        # Cycle safety: parent cycle falls through; no room means null.
        self.assertIsNone(r["cycleNull"])
        self.assertEqual(r["cycleFallback"]["key"], "room:grp:other")
        # 3. linked schedule theme (excluding default themes).
        self.assertEqual(r["linkedTheme"]["key"], "theme:T1")
        self.assertEqual(r["linkedTheme"]["color"], "rose")
        self.assertIsNone(r["defaultThemeNotIdentity"])
        # 4. room_id pointing at another task follows that task's topic.
        self.assertEqual(r["taskRoomRef"]["key"], "room:grp:goal")
        # 5. self task:N only when explicitly colored.
        self.assertEqual(r["selfColored"]["key"], "room:task:13")
        self.assertEqual(r["selfColored"]["color"], "amber")
        self.assertIsNone(r["selfUncolored"])

        # Schedule priority: task_id first, then room_id, then non-default theme.
        self.assertEqual(r["schedTaskFirst"]["key"], "room:grp:goal")
        self.assertEqual(r["schedRoom"]["key"], "room:grp:other")
        self.assertEqual(r["schedTheme"]["key"], "theme:T3")
        self.assertEqual(r["schedTheme"]["color"], "pink")
        self.assertIsNone(r["schedDefaultTheme"])

        # normalize() preserves allowlisted room/topic colors and drops junk.
        rooms = {room["id"]: room for room in r["normalizedRooms"]}
        self.assertEqual(rooms["grp:a"]["color"], "rose")
        self.assertIsNone(rooms["grp:b"]["color"])
        self.assertEqual(r["normalizedTopicColors"], {"theme:T1": "rose"})


class BoardTopicColorLiveChromeTests(_BrokerMixin, unittest.TestCase):
    BROKER_EXTRA_ENV: dict[str, str] = {}

    @classmethod
    def setUpClass(cls) -> None:
        from tests import test_ui_cdp_gateway as cdp

        bun = shutil.which("bun")
        chrome = cdp.discover_binary(
            ["PEERS_CHROME_BIN", "CHROME_BIN", "CHROMIUM_BIN"],
            ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
            ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
        )
        if not bun or not chrome:
            raise unittest.SkipTest("bun and Chrome/Chromium are required for live topic-color screenshots")

        cls.tmp = tempfile.TemporaryDirectory(prefix="topic-colors-live-")
        cls.db_path = Path(cls.tmp.name) / "peers.db"
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.token = TOKEN
        cls.broker = subprocess.Popen(
            [bun, str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=_broker_env(cls.port, cls.db_path, extra_env=cls.BROKER_EXTRA_ENV or None),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cls._wait_health_cls(cls.broker)

        cls.chrome_tmp = tempfile.TemporaryDirectory(prefix="topic-colors-chrome-")
        args = [
            "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-background-networking", "--user-data-dir=" + cls.chrome_tmp.name,
            "--remote-debugging-pipe",
        ]
        if sys.platform.startswith("linux"):
            args.extend(["--no-sandbox", "--disable-dev-shm-usage"])
        p2c_r, p2c_w = os.pipe()
        c2p_r, c2p_w = os.pipe()
        cls.chrome = subprocess.Popen(
            [sys.executable, "-c", cdp.FD_TRAMPOLINE, str(p2c_r), str(c2p_w), chrome] + args,
            pass_fds=(p2c_r, c2p_w),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(p2c_r)
        os.close(c2p_w)
        cls.cdp = cdp.PipeCDP(cls.chrome, c2p_r, p2c_w, lambda: "")
        target = cls.cdp.command("Target.createTarget", {"url": "about:blank"})["targetId"]
        cls.session = cls.cdp.command("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        cls.cdp.command("Runtime.enable", session_id=cls.session)
        cls.cdp.command("Page.enable", session_id=cls.session)
        cls.cdp.command("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 820, "deviceScaleFactor": 1, "mobile": False}, session_id=cls.session)
        cls.cdp.command("Emulation.setTimezoneOverride", {"timezoneId": "Asia/Seoul"}, session_id=cls.session)
        injected = (
            "localStorage.setItem('peers_bridge.token'," + json.dumps(TOKEN) + ");"
            "localStorage.setItem('peers_bridge.lang','ko');"
            "localStorage.setItem('peers_bridge.onboardingDismissed','1');"
            "localStorage.setItem('peers_bridge.boardViewMode','board');"
        )
        cls.cdp.command("Page.addScriptToEvaluateOnNewDocument", {"source": injected}, session_id=cls.session)
        cls.cdp.command("Page.navigate", {"url": cls.base + "/dashboard"}, session_id=cls.session)
        cls._wait_js_cls("document.readyState==='complete' && !!document.getElementById('toggleBoard') && !!document.getElementById('boardSpace')")

    @classmethod
    def _wait_health_cls(cls, proc: subprocess.Popen, timeout: float = 12.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(cls.base + "/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Broker failed to start in time")

    @classmethod
    def _wait_js_cls(cls, expression: str, timeout: float = 12.0) -> None:
        deadline = time.monotonic() + timeout
        last: Exception | None = None
        while time.monotonic() < deadline:
            try:
                if cls.cdp.evaluate(cls.session, expression, timeout=4):
                    return
            except Exception as exc:  # noqa: BLE001 - retry loop
                last = exc
            time.sleep(0.05)
        raise AssertionError(f"Timed out waiting for {expression}: {last}")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.cdp.command("Browser.close", timeout=2)
        except Exception:
            pass
        if getattr(cls, "chrome", None):
            try:
                cls.chrome.wait(timeout=3)
            except Exception:
                cls.chrome.kill()
        if getattr(cls, "broker", None):
            cls.broker.terminate()
            try:
                cls.broker.wait(timeout=3)
            except Exception:
                cls.broker.kill()
        for name in ("chrome_tmp", "tmp"):
            if getattr(cls, name, None):
                getattr(cls, name).cleanup()

    def _screenshot(self, name: str) -> Path:
        QA_DIR.mkdir(parents=True, exist_ok=True)
        data = self.cdp.command("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False}, session_id=self.session, timeout=15)
        path = QA_DIR / name
        path.write_bytes(base64.b64decode(data.get("data") or ""))
        return path

    def test_real_chrome_screenshots_board_list_schedule_and_popover(self) -> None:
        bot_a = self._create_bot("ColorBotA")
        bot_b = self._create_bot("ColorBotB")
        room_goal = self._create_room("grp:goal", "결제 개선", [bot_a])
        room_alpha = self._create_room("grp:alpha", "온보딩 정리", [bot_b])
        room_beta = self._create_room("grp:beta", "릴리즈 준비", [bot_a, bot_b])
        self.assertEqual({room_goal["color"], room_alpha["color"], room_beta["color"]}, {"emerald", "sky", "violet"})

        now = datetime.now(timezone.utc)
        start = now + timedelta(minutes=20)
        task_specs = [
            ("결제 실패율 낮추기", "in_progress", "high", "grp:goal", None, "결제 개선"),
            ("온보딩 문서 업데이트", "review", "normal", None, "grp:alpha", "온보딩 정리"),
            ("릴리즈 체크리스트 정리", "queued", "normal", None, "grp:beta", "릴리즈 준비"),
        ]
        for index, (title, status, priority, parent_room, room_id, theme) in enumerate(task_specs):
            body: dict[str, Any] = {
                "title": title,
                "status": status,
                "priority": priority,
                "assignees": [bot_a if index != 1 else bot_b],
                "scheduled_at": (start + timedelta(minutes=index * 35)).isoformat().replace("+00:00", "Z"),
                "theme": theme,
                "duration_min": 30,
            }
            if parent_room:
                body["parent_room_id"] = parent_room
            if room_id:
                body["room_id"] = room_id
            status_code, created = self._req("POST", "/api/tasks", body)
            self.assertEqual(status_code, 201, created)

        # Open Board and wait for topic-decorated cards.
        self.cdp.evaluate(self.session, "document.getElementById('toggleBoard').click()")
        self._wait_js_cls("document.getElementById('boardSpace').dataset.boardContentSig !== undefined")
        self._wait_js_cls("document.querySelectorAll('.task-card[data-topic-color]').length >= 3")
        card_colors = json.loads(self.cdp.evaluate(self.session, "JSON.stringify([...document.querySelectorAll('.task-card[data-topic-color]')].map(c => ({id:c.dataset.taskId,color:c.dataset.topicColor,label:c.querySelector('.topic-chip-label')?.textContent||'',status:c.querySelector('.topic-status-pill')?.textContent||''})))"))
        self.assertEqual(len({c["color"] for c in card_colors}), 3, card_colors)
        self.assertTrue(all(c["label"] for c in card_colors), "topic title text must remain visible")
        self.assertTrue(all(c["status"] for c in card_colors), "compact progress status indicator must render")
        self.assertEqual(self.cdp.evaluate(self.session, "document.documentElement.dataset.theme || 'dark'"), "dark")
        p1 = self._screenshot("01-board-dark.png")
        self.assertGreater(p1.stat().st_size, 10_000)

        # Light theme via real toggle button.
        self.cdp.evaluate(self.session, "document.getElementById('themeToggle').click()")
        self._wait_js_cls("document.documentElement.dataset.theme === 'light'")
        time.sleep(0.35)
        p2 = self._screenshot("01-board-light.png")
        self.assertGreater(p2.stat().st_size, 10_000)

        # List view in light theme.
        self.cdp.evaluate(self.session, "document.getElementById('boardViewListBtn').click()")
        self._wait_js_cls("document.querySelectorAll('.board-list-table tbody tr[data-topic-color]').length >= 3")
        list_rows = json.loads(self.cdp.evaluate(self.session, "JSON.stringify([...document.querySelectorAll('.board-list-table tbody tr[data-topic-color]')].map(r => ({color:r.dataset.topicColor,chip:r.querySelector('.board-list-meta .topic-chip-label')?.textContent||'',pills:[...r.querySelectorAll('.bl-st-pill')].map(p => Math.round(p.getBoundingClientRect().height))})))"))
        self.assertEqual(len({r["color"] for r in list_rows}), 3, list_rows)
        self.assertTrue(all(r["chip"] for r in list_rows), list_rows)
        self.assertTrue(all(all(h >= 24 for h in r["pills"]) for r in list_rows), f"status pills must stay >= 24px: {list_rows}")
        p3 = self._screenshot("02-list-light.png")
        self.assertGreater(p3.stat().st_size, 10_000)

        # Schedule view in light theme.
        self.cdp.evaluate(self.session, "document.getElementById('toggleSchedule').click()")
        self._wait_js_cls("!document.getElementById('scheduleSpace').classList.contains('hidden') && document.querySelectorAll('.sched-card[data-topic-color]').length >= 3")
        sched = json.loads(self.cdp.evaluate(self.session, "JSON.stringify([...document.querySelectorAll('.sched-card[data-topic-color]')].map(c => ({color:c.dataset.topicColor,grip:c.querySelector('.sched-card-move-grip') ? getComputedStyle(c.querySelector('.sched-card-move-grip')).opacity : null,dot:c.querySelector('.sched-card-status-dot') ? getComputedStyle(c.querySelector('.sched-card-status-dot')).backgroundColor : null,theme:c.querySelector('.sched-card-theme')?.textContent||''})))"))
        self.assertGreaterEqual(len(sched), 3, sched)
        self.assertTrue(all(c["grip"] == "1" for c in sched), f"schedule topic bar must be fully opaque: {sched}")
        self.assertTrue(all(c["dot"] for c in sched), "status dot must remain for progress status")
        p4 = self._screenshot("03-schedule-light.png")
        self.assertGreater(p4.stat().st_size, 10_000)

        # Click a schedule topic chip to open the anchored swatch popover.
        clicked_key = json.loads(self.cdp.evaluate(self.session, "JSON.stringify((()=>{const c=document.querySelector('.sched-card[data-topic-color] .sched-card-theme[data-topic-swatch-trigger]');return c?c.closest('.sched-card').dataset.topicKey:'';})())") )
        self.assertTrue(clicked_key.startswith('room:') or clicked_key.startswith('theme:'), clicked_key)
        self.cdp.evaluate(self.session, "document.querySelector('.sched-card[data-topic-color] .sched-card-theme[data-topic-swatch-trigger]').click()")
        self._wait_js_cls("document.getElementById('topicColorPopover') && !document.getElementById('topicColorPopover').hidden && document.querySelectorAll('#topicColorPopover .topic-color-swatch').length === 11")
        p5 = self._screenshot("04-swatch-popover.png")
        self.assertGreater(p5.stat().st_size, 10_000)

        # Choose a color in the popover and verify immediate persistence + SSE update.
        self.cdp.evaluate(self.session, "document.querySelector('#topicColorPopover .topic-color-swatch[data-color-id=\"rose\"]').click()")
        self._wait_js_cls("document.getElementById('topicColorPopover').hidden")
        sel_js = json.dumps('.sched-card[data-topic-key="' + clicked_key.replace('\\', '\\\\').replace('"', '\\"') + '"]')
        self._wait_js_cls(f"document.querySelector({sel_js})?.dataset.topicColor === 'rose'")
        status, snap = self._req("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        if clicked_key.startswith('room:'):
            room_by_id = {room["id"]: room for room in snap.get("rooms", [])}
            self.assertEqual(room_by_id[clicked_key[5:]].get("color"), "rose")
        else:
            self.assertEqual(snap["topic_colors"].get(clicked_key), "rose")
        for path in (p1, p2, p3, p4, p5):
            self.assertTrue(path.exists() and path.stat().st_size > 10_000, path)


if __name__ == "__main__":
    unittest.main()
