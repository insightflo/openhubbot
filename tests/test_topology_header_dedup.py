"""Topology header deduplication regression tests (static + real headless Chrome DOM)."""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_HTML = ROOT / "dashboard.html"
SHELL_HTML = ROOT / "web" / "dashboard" / "markup" / "00-shell-board-schedule.html"
OVERVIEW_CSS = ROOT / "web" / "dashboard" / "styles" / "40-home-overview.css"

sys.path.insert(0, str(ROOT / "tests"))
import test_ui_cdp_gateway as cdp_mod


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _make_overlap_snapshot() -> dict:
    """5 bots: 3 online (2 of them working/waiting -> overlaps online!), 2 offline, 3 managed, 14 queued msgs."""
    now = datetime.now(timezone.utc)
    return {
        "ts": _utc_iso(now),
        "hub": {"port": 7890, "remote": False, "sse_peer_clients": 3, "sse_dashboard_clients": 1},
        "stats": {"messages_undelivered": 14, "msg_per_min": 4.2, "delivery_rate": 0.96},
        "peers": [
            {"id": "me", "role": "human", "alias": "나", "status": "online", "last_seen": _utc_iso(now)},
            {
                "id": "bot-alpha",
                "role": "bot",
                "alias": "Alpha",
                "status": "online",
                "online": True,
                "managed": True,
                "activity": "working",
                "activity_state": "working",
                "working": True,
                "undelivered_count": 9,
                "last_seen": _utc_iso(now),
            },
            {
                "id": "bot-beta",
                "role": "bot",
                "alias": "Beta",
                "status": "online",
                "online": True,
                "managed": True,
                "undelivered_count": 0,
                "last_seen": _utc_iso(now),
            },
            {
                "id": "bot-gamma",
                "role": "bot",
                "alias": "Gamma",
                "status": "online",
                "online": True,
                "managed": False,
                "undelivered_count": 0,
                "last_seen": _utc_iso(now),
            },
            {
                "id": "bot-delta",
                "role": "bot",
                "alias": "Delta",
                "status": "offline",
                "online": False,
                "managed": True,
                "undelivered_count": 5,
                "last_seen": _utc_iso(now - timedelta(hours=3)),
            },
            {
                "id": "bot-eps",
                "role": "bot",
                "alias": "Epsilon",
                "status": "offline",
                "online": False,
                "managed": False,
                "undelivered_count": 0,
                "last_seen": _utc_iso(now - timedelta(hours=5)),
            },
        ],
        "deleted_peers": [],
        "recent_messages": [
            {
                "id": 101,
                "from_id": "bot-alpha",
                "to_id": "bot-beta",
                "text": "Syncing build status",
                "sent_at": _utc_iso(now - timedelta(seconds=30)),
                "delivered": True,
            }
        ],
        "topology_edges": [
            {"from": "bot-alpha", "to": "bot-beta", "count": 4, "last_at": _utc_iso(now - timedelta(seconds=30))}
        ],
        "tasks": [],
        "approvals": [],
        "rooms": [],
        "schedules_summary": {"total": 0, "pending": 0, "done": 0, "hold": 0, "deferred": 0, "items": []},
    }


def _start_server():
    dashboard_bytes = DASHBOARD_HTML.read_bytes()
    snap = _make_overlap_snapshot()
    stop_event = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            self._json({"ok": True, "authenticated": True, "auth_required": False})

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/", "/dashboard.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(dashboard_bytes)))
                self.end_headers()
                self.wfile.write(dashboard_bytes)
                return
            if path.startswith("/api/auth"):
                self._json({"ok": True, "authenticated": True, "auth_required": False})
                return
            if path == "/api/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    self.wfile.write(b": ok\n\n")
                    self.wfile.flush()
                    while not stop_event.is_set():
                        time.sleep(0.3)
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except OSError:
                    return
                return
            if path == "/api/snapshot":
                self._json(snap)
                return
            if path == "/api/inbox":
                self._json({"counts": {"decide": 0, "unblock": 0, "respond": 0, "activity": 0, "total_action": 0}, "decide": [], "unblock": [], "respond": [], "activity": []})
                return
            self._json({"ok": True})

    server = cdp_mod.QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, port, stop_event


class TopologyHeaderDedupStaticTests(unittest.TestCase):
    def test_topline_navigation_only_and_local_unified_status_controls(self) -> None:
        shell = SHELL_HTML.read_text(encoding="utf-8")
        topline_start = shell.index('<div class="topline">')
        topline_end = shell.index('<div class="instruments"', topline_start)
        topline = shell[topline_start:topline_end]
        self.assertNotIn('id="viewFilters"', topline)
        self.assertIn('id="homeSurfaceSwitch"', topline)

        canvas_head_start = shell.index('<div class="canvas-head">')
        canvas_head_end = shell.index('<section id="onboardingChecklistCard"', canvas_head_start)
        canvas_head = shell[canvas_head_start:canvas_head_end]
        self.assertIn('id="viewFilters"', canvas_head)
        for pill_id in ("topoAllPill", "topoOnlinePill", "topoWorkingPill", "topoOfflinePill", "topoManagedPill"):
            self.assertIn(f'id="{pill_id}"', canvas_head)
        self.assertNotIn('id="topoQueuedPill"', canvas_head)

        # Legacy duplicate lights hidden in markup; single queue indicator clearly labeled
        for legacy_id in ("onlineLight", "workingLight", "offlineLight"):
            m = re.search(rf'<button\b[^>]*id="{legacy_id}"[^>]*>', shell)
            self.assertIsNotNone(m)
            self.assertIn(" hidden", m.group(0))
        self.assertIn('<span id="queueLightLabel">미전달 메시지</span>', shell)
        self.assertNotIn("아직 봇에게 전달되지 않은", shell)
        self.assertIn("사람 미확인·봇 전달 대기 합산", shell)
        self.assertIn("사람 미확인·봇 미전달 합산 건수입니다", shell)

        # Duplicate camera Fit All & Reset hidden; Online zoom clarified
        for dup_id in ("topoZoomFitBtn", "topoZoomResetBtn"):
            m = re.search(rf'<button\b[^>]*id="{dup_id}"[^>]*>', shell)
            self.assertIsNotNone(m)
            self.assertIn(" hidden", m.group(0))
        self.assertIn('>온라인 맞춤</button>', shell)

        # Bottom legend omits repeated 4 status dots, keeps edge gradient hint & visible count
        foot_start = shell.index('<div class="canvas-foot">')
        foot_end = shell.index("</div>", shell.index('id="visibleCount"', foot_start)) + 6
        foot = shell[foot_start:foot_end]
        for removed in ("legendOnlineText", "legendWorkingText", "legendOfflineText", "legendQueuedText"):
            self.assertNotIn(removed, foot)
        self.assertIn('id="legendGradientText"', foot)
        self.assertIn('id="visibleCount"', foot)


class TopologyHeaderDedupChromeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.chrome_bin = cdp_mod.discover_binary(
            ["PEERS_CHROME_BIN", "CHROME_BIN", "CHROMIUM_BIN"],
            ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
            ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
        )
        if not cls.chrome_bin:
            raise unittest.SkipTest("Chrome/Chromium binary not found")
        cls.server, cls.port, cls.stop_event = _start_server()

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "stop_event", None):
            cls.stop_event.set()
        if getattr(cls, "server", None):
            cls.server.shutdown()
            cls.server.server_close()

    def _run_in_chrome(self, width: int, height: int, mobile: bool, script: str) -> dict:
        with tempfile.TemporaryDirectory(prefix="topo-dedup-cdp-") as profile_dir:
            args = [
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows",
                "--user-data-dir=" + profile_dir,
                "--remote-debugging-pipe",
            ]
            if platform.system().lower() == "linux":
                args.extend(["--no-sandbox", "--disable-dev-shm-usage"])
            p2c_r, p2c_w = os.pipe()
            c2p_r, c2p_w = os.pipe()
            proc = subprocess.Popen(
                [sys.executable, "-c", cdp_mod.FD_TRAMPOLINE, str(p2c_r), str(c2p_w), self.chrome_bin] + args,
                pass_fds=(p2c_r, c2p_w),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            os.close(p2c_r)
            os.close(c2p_w)
            cdp = cdp_mod.PipeCDP(proc, c2p_r, p2c_w, lambda: "")
            try:
                tid = cdp.command("Target.createTarget", {"url": "about:blank"})["targetId"]
                sid = cdp.command("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]
                cdp.command("Page.enable", {}, session_id=sid)
                cdp.command("Runtime.enable", {}, session_id=sid)
                cdp.command(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": mobile},
                    session_id=sid,
                )
                cdp.command(
                    "Page.addScriptToEvaluateOnNewDocument",
                    {
                        "source": f"""
                        try {{
                          localStorage.setItem('peers_bridge.theme', 'light');
                          localStorage.setItem('peers_bridge.lang', 'ko');
                          localStorage.setItem('peers_bridge.onboardingDismissed', '1');
                          localStorage.setItem('peers_bridge.starBannerDismissedAt', String(Date.now()));
                          localStorage.setItem('peers_bridge.tourDone', '1');
                          localStorage.setItem('peers_bridge.instrumentsCollapsed', {json.dumps('1' if mobile else '0')});
                        }} catch {{}}
                        """
                    },
                    session_id=sid,
                )
                cdp.command("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/#topology"}, session_id=sid)
                time.sleep(1.3)
                res = cdp.command("Runtime.evaluate", {"expression": script, "returnByValue": True}, session_id=sid)
                self.assertNotIn("exceptionDetails", res, f"JS exception: {res}")
                return res["result"]["value"]
            finally:
                try:
                    cdp.command("Browser.close", {}, timeout=3)
                except Exception:
                    pass
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()

    def test_desktop_rendered_dom_single_occurrence_authoritative_counts_and_interactions(self) -> None:
        script = r"""
        (() => {
          if (typeof setHomeSurface === 'function') setHomeSurface('topology');
          const isVis = (el) => {
            if (!el) return false;
            const cs = getComputedStyle(el);
            if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          };

          // 1. .topline must NOT have #viewFilters or status filter buttons
          const toplineHasFilters = Boolean(document.querySelector('.topline #viewFilters'));

          // 2. Count visible occurrences of status / queue labels across header + canvas chrome
          const chromeBtns = [...document.querySelectorAll('header button, .canvas-head button, .canvas-foot button')].filter(isVis);
          const countByLabel = (lbl) => chromeBtns.filter(b => {
            const txt = (b.textContent || '').trim();
            return txt.startsWith(lbl);
          }).length;

          const visibleCounts = {
            online: countByLabel('온라인'),
            working: countByLabel('작업 중'),
            offline: countByLabel('오프라인'),
            queued: countByLabel('미전달 메시지'),
          };
          // Exclude '온라인 맞춤' camera button when counting bot status filter pills
          const visibleStatusOnline = chromeBtns.filter(b => b.id !== 'topoZoomOnlineBtn' && (b.textContent || '').trim().startsWith('온라인')).length;

          // Legacy hidden pills must NOT be visible
          const legacyVisible = ['onlineLight', 'workingLight', 'offlineLight', 'topoQueuedPill', 'topoZoomFitBtn', 'topoZoomResetBtn']
            .filter(id => isVis(document.getElementById(id)));

          // 3. Authoritative counts: 5 bots total, 3 online, 2 working (overlapping online!), 2 offline, 3 managed
          const authCounts = {
            all: Number(document.getElementById('topoAllCount').textContent),
            online: Number(document.getElementById('topoOnlineCount').textContent),
            working: Number(document.getElementById('topoWorkingCount').textContent),
            offline: Number(document.getElementById('topoOfflineCount').textContent),
            managed: Number(document.getElementById('topoManagedCount').textContent),
            queued: Number(document.getElementById('queuedCount').textContent),
          };

          // 4. Filter click behavior (single firing, toggle back to all on second click)
          const activeFilterKey = () => {
            const active = [...document.querySelectorAll('#viewFilters button[data-filter]')]
              .find(b => b.getAttribute('aria-pressed') === 'true');
            return active ? active.dataset.filter : null;
          };
          const visiblePeerNodeCount = () => document.querySelectorAll('#topology .peer-node').length;
          const clicks = {};
          for (const [id, key] of [
            ['topoOnlinePill', 'online'],
            ['topoWorkingPill', 'working'],
            ['topoOfflinePill', 'offline'],
            ['topoManagedPill', 'managed'],
          ]) {
            const btn = document.getElementById(id);
            btn.click();
            const activeAfterFirst = {
              filter: activeFilterKey(),
              pressed: btn.getAttribute('aria-pressed'),
              visiblePeers: visiblePeerNodeCount(),
            };
            btn.click();
            const activeAfterSecond = {
              filter: activeFilterKey(),
              pressed: btn.getAttribute('aria-pressed'),
              visiblePeers: visiblePeerNodeCount(),
            };
            clicks[key] = { activeAfterFirst, activeAfterSecond };
          }
          document.getElementById('topoAllPill').click();
          const allAfterClick = {
            filter: activeFilterKey(),
            pressed: document.getElementById('topoAllPill').getAttribute('aria-pressed'),
          };

          // 5. Clicking #queueLight opens #queueBreakdownPopover; close button closes it
          const qLightEl = document.getElementById('queueLight');
          const queueLightKoCopy = {
            title: qLightEl.title,
            ariaLabel: qLightEl.getAttribute('aria-label') || '',
          };
          qLightEl.click();
          const queuePopoverOpen = !document.getElementById('queueBreakdownPopover').hidden;
          const queuePopoverTotal = document.getElementById('queuePopoverTotal').textContent;
          const queuePopoverSubKo = document.getElementById('queuePopoverSub').textContent;
          document.getElementById('queuePopoverClose').click();
          const queuePopoverClosed = document.getElementById('queueBreakdownPopover').hidden;

          // 6. Camera controls visible set & Online zoom behavior via real SVG viewBox
          const visCamBtns = [...document.querySelectorAll('.camera-controls button')].filter(isVis).map(b => ({
            id: b.id,
            text: (b.textContent || '').trim(),
          }));
          const svgEl = document.getElementById('topology');
          const vbBefore = svgEl.getAttribute('viewBox') || '';
          document.getElementById('topoZoomOnlineBtn').click();
          const vbAfterOnlineZoom = svgEl.getAttribute('viewBox') || '';
          document.getElementById('fitCamera').click();
          const vbAfterFit = svgEl.getAttribute('viewBox') || '';

          // 7. Bottom legend omits 4 status dots, keeps edge gradient hint + visibleCount
          const legendSpans = [...document.querySelectorAll('.canvas-foot .legend > span')].filter(isVis).map(s => s.textContent.trim());
          const visibleCountText = document.getElementById('visibleCount').textContent.trim();

          // 8. EN language switch via real #langToggle button preserves counts & updates labels cleanly
          document.getElementById('langToggle').click();
          qLightEl.click();
          const queuePopoverSubEn = document.getElementById('queuePopoverSub').textContent;
          document.getElementById('queuePopoverClose').click();
          const enLabels = {
            all: document.getElementById('topoAllLabel').textContent,
            allCount: document.getElementById('topoAllCount').textContent,
            online: document.getElementById('topoOnlineLabel').textContent,
            working: document.getElementById('topoWorkingLabel').textContent,
            offline: document.getElementById('topoOfflineLabel').textContent,
            managed: document.getElementById('topoManagedLabel').textContent,
            queued: document.getElementById('queueLightLabel').textContent,
            queuedTitle: qLightEl.title,
            queuedAria: qLightEl.getAttribute('aria-label') || '',
            queuedSubEn: queuePopoverSubEn,
            fitOnline: document.getElementById('topoZoomOnlineBtn').textContent,
          };

          // 9. Zero clipped controls on desktop
          const clipped = chromeBtns.filter(b => b.getBoundingClientRect().right > window.innerWidth + 1).map(b => b.id);

          return {
            toplineHasFilters,
            visibleStatusOnline,
            visibleCounts,
            legacyVisible,
            authCounts,
            clicks,
            allAfterClick,
            queueLightKoCopy,
            queuePopoverOpen,
            queuePopoverTotal,
            queuePopoverSubKo,
            queuePopoverClosed,
            visCamBtns,
            vbBefore,
            vbAfterOnlineZoom,
            vbAfterFit,
            legendSpans,
            visibleCountText,
            enLabels,
            clipped,
          };
        })()
        """
        out = self._run_in_chrome(1280, 720, False, script)
        self.assertFalse(out["toplineHasFilters"])
        self.assertEqual(out["visibleStatusOnline"], 1)
        self.assertEqual(out["visibleCounts"]["working"], 1)
        self.assertEqual(out["visibleCounts"]["offline"], 1)
        self.assertEqual(out["visibleCounts"]["queued"], 1)
        self.assertEqual(out["legacyVisible"], [])

        # Authoritative non-additive check: online(3) + working(2) + offline(2) == 7 != all(5)
        ac = out["authCounts"]
        self.assertEqual(ac["all"], 5)
        self.assertEqual(ac["online"], 3)
        self.assertEqual(ac["working"], 2)
        self.assertEqual(ac["offline"], 2)
        self.assertEqual(ac["managed"], 3)
        self.assertEqual(ac["queued"], 14)
        self.assertNotEqual(ac["all"], ac["online"] + ac["working"] + ac["offline"])

        for key in ("online", "working", "offline", "managed"):
            self.assertEqual(out["clicks"][key]["activeAfterFirst"]["filter"], key)
            self.assertEqual(out["clicks"][key]["activeAfterFirst"]["pressed"], "true")
            self.assertEqual(out["clicks"][key]["activeAfterSecond"]["filter"], "all")
            self.assertEqual(out["clicks"][key]["activeAfterSecond"]["pressed"], "false")
        self.assertLess(
            out["clicks"]["offline"]["activeAfterFirst"]["visiblePeers"],
            out["clicks"]["offline"]["activeAfterSecond"]["visiblePeers"],
        )
        self.assertEqual(out["allAfterClick"], {"filter": "all", "pressed": "true"})

        self.assertTrue(out["queuePopoverOpen"])
        self.assertEqual(out["queuePopoverTotal"], "14건")
        self.assertTrue(out["queuePopoverClosed"])
        # Honest combined-scope copy (human unconfirmed + bot undelivered), zero bot-only wording
        self.assertIn("사람 미확인", out["queueLightKoCopy"]["title"])
        self.assertIn("사람 미확인", out["queueLightKoCopy"]["ariaLabel"])
        self.assertNotIn("아직 봇에게 전달되지 않은", out["queueLightKoCopy"]["title"])
        self.assertNotIn("아직 봇에게 전달되지 않은", out["queueLightKoCopy"]["ariaLabel"])
        self.assertIn("사람 미확인·봇 미전달 합산", out["queuePopoverSubKo"])
        self.assertNotIn("아직 봇에게 전달되지 않은", out["queuePopoverSubKo"])

        self.assertEqual(
            out["visCamBtns"],
            [
                {"id": "zoomOut", "text": "−"},
                {"id": "zoomIn", "text": "+"},
                {"id": "fitCamera", "text": "맞춤"},
                {"id": "autoLayout", "text": "자동 정렬"},
                {"id": "topoZoomOnlineBtn", "text": "온라인 맞춤"},
            ],
        )
        self.assertNotEqual(out["vbBefore"], out["vbAfterOnlineZoom"])
        self.assertEqual(out["vbBefore"], out["vbAfterFit"])

        self.assertEqual(out["legendSpans"], ["선 끝 색 = 상대 봇 색 (화살표 = 보낸 쪽)"])
        self.assertTrue(out["visibleCountText"])

        self.assertEqual(
            {k: out["enLabels"][k] for k in ("all", "allCount", "online", "working", "offline", "managed", "queued", "fitOnline")},
            {
                "all": "All",
                "allCount": "5",
                "online": "Online",
                "working": "Working",
                "offline": "Offline",
                "managed": "Saved",
                "queued": "Queued msgs",
                "fitOnline": "Fit Online",
            },
        )
        self.assertIn("human unconfirmed", out["enLabels"]["queuedTitle"].lower())
        self.assertIn("human unconfirmed", out["enLabels"]["queuedAria"].lower())
        self.assertNotIn("not yet delivered to a bot", out["enLabels"]["queuedTitle"].lower())
        self.assertIn("unconfirmed human messages", out["enLabels"]["queuedSubEn"].lower())
        self.assertIn("undelivered bot messages", out["enLabels"]["queuedSubEn"].lower())
        self.assertNotIn("not yet delivered to", out["enLabels"]["queuedSubEn"].lower())
        self.assertEqual(out["clipped"], [])

    def test_mobile_360x640_layout_shows_unified_filters_and_zero_clipped_controls(self) -> None:
        script = r"""
        (() => {
          if (typeof setHomeSurface === 'function') setHomeSurface('topology');
          const isVis = (el) => {
            if (!el) return false;
            const cs = getComputedStyle(el);
            if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          };
          const visPills = ['topoAllPill', 'topoOnlinePill', 'topoWorkingPill', 'topoOfflinePill', 'topoManagedPill']
            .filter(id => isVis(document.getElementById(id)));
          const visCam = [...document.querySelectorAll('.camera-controls button')].filter(isVis).map(b => b.id);
          const allVisBtns = [...document.querySelectorAll('header button, .canvas-head button, .canvas-foot button')].filter(isVis);
          const clipped = allVisBtns.filter(b => b.getBoundingClientRect().right > window.innerWidth + 1).map(b => b.id);
          const tallWrapped = [...document.querySelectorAll('.camera-controls button')].filter(isVis)
            .filter(b => b.getBoundingClientRect().height > 32).map(b => b.id);
          const legendSpans = [...document.querySelectorAll('.canvas-foot .legend > span')].filter(isVis).map(s => s.textContent.trim());
          return { visPills, visCam, clipped, tallWrapped, legendSpans };
        })()
        """
        out = self._run_in_chrome(360, 640, True, script)
        self.assertEqual(out["visPills"], ["topoAllPill", "topoOnlinePill", "topoWorkingPill", "topoOfflinePill", "topoManagedPill"])
        self.assertEqual(out["visCam"], ["zoomOut", "zoomIn", "fitCamera", "autoLayout", "topoZoomOnlineBtn"])
        self.assertEqual(out["clipped"], [])
        self.assertEqual(out["tallWrapped"], [])
        self.assertEqual(out["legendSpans"], ["선 끝 색 = 상대 봇 색 (화살표 = 보낸 쪽)"])


if __name__ == "__main__":
    unittest.main()
